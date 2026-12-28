from __future__ import annotations

import math
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from .store import Store


class JobCancelled(Exception):
    pass


_UNSET = object()


def error_summary(error: str | None) -> str:

    if not error:
        return ""
    return str(error).splitlines()[0].strip()[:500]


@dataclass
class JobContext:
    job_id: str
    store: Store
    cancelled: threading.Event
    _last_progress: float = field(default=0.01, init=False, repr=False)
    _progress_lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _publish: Callable[[str, dict[str, Any]], None] | None = field(default=None, repr=False)

    def update(
        self,
        *,
        progress: float | None = None,
        stage: str | None = None,
        message: str | None = None,
    ) -> None:
        with self._progress_lock:
            fields: dict[str, Any] = {}
            if progress is not None:
                requested = max(0.0, min(1.0, float(progress)))
                self._last_progress = max(self._last_progress, requested)
                fields["progress"] = self._last_progress
            if stage is not None:
                fields["stage"] = stage
            if message is not None:
                fields["message"] = message
            if not fields:
                return
            if self._publish is not None:
                self._publish(self.job_id, fields)
            elif not self.cancelled.is_set():
                self.store.update_job(self.job_id, **fields)

    def check(self) -> None:
        if self.cancelled.is_set():
            raise JobCancelled()


Runner = Callable[[JobContext, dict[str, Any]], dict[str, Any]]


@dataclass
class _JobRecord:
    job_id: str
    event: threading.Event
    timeout: float | None = None
    future: Future[None] | None = None
    watchdog: threading.Timer | None = None
    state: str = "queued"
    terminal: bool = False


class JobManager:
    def __init__(
        self,
        store: Store,
        max_workers: int = 3,
        timeout: float | None = None,
        *,
        watchdog_timeout: float | None = None,
        job_timeout: float | None = None,
        global_timeout: float | None = None,
    ):
        self.store = store
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="bilidock-job")
        self._default_timeout = self._normalize_timeout(
            timeout
            if timeout is not None
            else watchdog_timeout
            if watchdog_timeout is not None
            else job_timeout
            if job_timeout is not None
            else global_timeout,
        )
        self._events: dict[str, threading.Event] = {}
        self._futures: dict[str, Future[None]] = {}
        self._watchdogs: dict[str, threading.Timer] = {}
        self._records: dict[str, _JobRecord] = {}
        self._lock = threading.Lock()
        self._closed = False

    @staticmethod
    def _normalize_timeout(value: float | None) -> float | None:
        if value is None:
            return None
        try:
            value = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("job timeout must be a finite number") from exc
        if not math.isfinite(value):
            raise ValueError("job timeout must be a finite number")
        return value if value > 0 else None

    def _resolve_timeout(
        self,
        timeout: float | None,
        watchdog_timeout: float | None,
        job_timeout: float | None,
    ) -> float | None:
        value = timeout
        if value is None:
            value = watchdog_timeout
        if value is None:
            value = job_timeout
        return self._default_timeout if value is None else self._normalize_timeout(value)

    def submit(
        self,
        kind: str,
        payload: dict[str, Any],
        runner: Runner,
        *,
        timeout: float | None = None,
        watchdog_timeout: float | None = None,
        job_timeout: float | None = None,
    ) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:16]
        job = {
            "id": job_id,
            "kind": kind,
            "status": "queued",
            "stage": "排队中",
            "message": "",
            "progress": 0.0,
            "payload": payload,
        }
        event = threading.Event()
        record = _JobRecord(
            job_id=job_id,
            event=event,
            timeout=self._resolve_timeout(timeout, watchdog_timeout, job_timeout),
        )
        with self._lock:
            if self._closed:
                raise RuntimeError("job manager is shut down")
            self.store.create_job(job)
            self._records[job_id] = record
            self._events[job_id] = event
            try:
                future = self._pool.submit(self._execute, job_id, kind, payload, runner, event)
            except BaseException as exc:
                record.terminal = True
                record.state = "error"
                detail = str(exc) or exc.__class__.__name__
                self.store.update_job(
                    job_id,
                    status="error",
                    stage="失败",
                    message=detail[:1000],
                    error=f"{detail}\n{traceback.format_exc(limit=4)}"[:4000],
                )
                self._records.pop(job_id, None)
                self._events.pop(job_id, None)
                raise
            record.future = future
            self._futures[job_id] = future
            if record.timeout is not None:
                timer = threading.Timer(record.timeout, self._watchdog, args=(record,))
                timer.daemon = True
                record.watchdog = timer
                self._watchdogs[job_id] = timer
                timer.start()
        return self.store.get_job(job_id) or job

    def _begin_running(self, job_id: str, event: threading.Event) -> bool:
        with self._lock:
            record = self._records.get(job_id)
            if record is None or record.terminal or event.is_set():
                return False
            record.state = "running"
            self.store.update_job(job_id, status="running", stage="开始", progress=0.01)
            return True

    def _publish_update(self, job_id: str, fields: dict[str, Any]) -> None:
        with self._lock:
            record = self._records.get(job_id)
            if record is None or record.terminal:
                return
            self.store.update_job(job_id, **fields)

    def _transition_locked(
        self,
        record: _JobRecord,
        status: str,
        *,
        stage: str,
        message: str,
        result: Any = _UNSET,
        error: str | object | None = _UNSET,
        progress: float | object = _UNSET,
    ) -> bool:
        if record.terminal:
            return False
        record.terminal = True
        record.state = status
        fields: dict[str, Any] = {"status": status, "stage": stage, "message": message}
        if result is not _UNSET:
            fields["result"] = result
        if error is not _UNSET:
            fields["error"] = error
        if progress is not _UNSET:
            fields["progress"] = progress
        self.store.update_job(record.job_id, **fields)
        return True

    def _finish_done(self, job_id: str, result: dict[str, Any]) -> bool:
        with self._lock:
            record = self._records.get(job_id)
            if record is None:
                return False
            return self._transition_locked(
                record,
                "done",
                stage="完成",
                message="",
                result=result,
                progress=1.0,
            )

    def _finish_cancelled(self, job_id: str) -> bool:
        with self._lock:
            record = self._records.get(job_id)
            if record is None:
                return False
            return self._transition_locked(record, "cancelled", stage="已取消", message="任务已取消")

    def _finish_error(self, job_id: str, exc: BaseException) -> bool:
        detail = str(exc) or exc.__class__.__name__
        with self._lock:
            record = self._records.get(job_id)
            if record is None:
                return False
            return self._transition_locked(
                record,
                "error",
                stage="失败",
                message=detail[:1000],
                error=f"{detail}\n{traceback.format_exc(limit=4)}"[:4000],
            )

    def _execute(
        self,
        job_id: str,
        kind: str,
        payload: dict[str, Any],
        runner: Runner,
        event: threading.Event,
    ) -> None:
        try:
            if not self._begin_running(job_id, event):
                return
            ctx = JobContext(job_id=job_id, store=self.store, cancelled=event, _publish=self._publish_update)
            if event.is_set():
                raise JobCancelled()
            result = runner(ctx, payload) or {}
            if event.is_set():
                raise JobCancelled()
            self._finish_done(job_id, result)
        except JobCancelled:
            self._finish_cancelled(job_id)
        except BaseException as exc:
            self._finish_error(job_id, exc)
        finally:
            self._cleanup_record(job_id)

    def _watchdog(self, record: _JobRecord) -> None:
        with self._lock:
            current = self._records.get(record.job_id)
            if current is not record or record.terminal:
                return
            record.event.set()
            cancelled_before_start = record.future.cancel() if record.future is not None else False
            timeout = record.timeout or 0
            self._transition_locked(
                record,
                "error",
                stage="超时",
                message="任务超时",
                error=f"job timeout after {timeout:g}s",
            )
            if cancelled_before_start:
                self._cleanup_record_locked(record.job_id, record)

    def _cleanup_record_locked(self, job_id: str, expected: _JobRecord | None = None) -> None:
        record = self._records.get(job_id)
        if record is None or (expected is not None and record is not expected):
            return
        self._records.pop(job_id, None)
        self._events.pop(job_id, None)
        self._futures.pop(job_id, None)
        self._watchdogs.pop(job_id, None)
        if record.watchdog is not None:
            record.watchdog.cancel()

    def _cleanup_record(self, job_id: str) -> None:
        with self._lock:
            self._cleanup_record_locked(job_id)

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            record = self._records.get(job_id)
            job = self.store.get_job(job_id)
            if not job or record is None:
                return False
            if record.terminal or job["status"] in ("done", "error", "cancelled"):
                return False
            record.event.set()
            cancelled_before_start = record.future.cancel() if record.future is not None else False
            transitioned = self._transition_locked(record, "cancelled", stage="已取消", message="任务已取消")
            if record.watchdog is not None:
                record.watchdog.cancel()
            if cancelled_before_start:
                self._cleanup_record_locked(job_id, record)
            return transitioned

    def shutdown(self, wait: bool = True, *, timeout: float | None = None) -> None:
        with self._lock:
            records = list(self._records.values())
            self._closed = True
            for record in records:
                record.event.set()
                if record.future is not None:
                    record.future.cancel()
                self._transition_locked(record, "cancelled", stage="已取消", message="任务已取消")
                if record.watchdog is not None:
                    record.watchdog.cancel()

        if wait and timeout is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            end = time.monotonic() + max(0.0, float(timeout))
            for thread in list(getattr(self._pool, "_threads", ())):
                remaining = end - time.monotonic()
                if remaining <= 0:
                    break
                thread.join(remaining)
        else:
            self._pool.shutdown(wait=wait, cancel_futures=True)

        with self._lock:
            self._records.clear()
            self._events.clear()
            self._futures.clear()
            self._watchdogs.clear()
