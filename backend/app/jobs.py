from __future__ import annotations

import threading
import traceback
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from .store import Store


class JobCancelled(Exception):
    pass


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

    def update(
        self,
        *,
        progress: float | None = None,
        stage: str | None = None,
        message: str | None = None,
    ) -> None:
        fields: dict[str, Any] = {}
        if progress is not None:
            requested = max(0.0, min(1.0, float(progress)))
            self._last_progress = max(self._last_progress, requested)
            fields["progress"] = self._last_progress
        if stage is not None:
            fields["stage"] = stage
        if message is not None:
            fields["message"] = message
        if fields:
            self.store.update_job(self.job_id, **fields)

    def check(self) -> None:
        if self.cancelled.is_set():
            raise JobCancelled()


Runner = Callable[[JobContext, dict[str, Any]], dict[str, Any]]


class JobManager:
    def __init__(self, store: Store, max_workers: int = 3):
        self.store = store
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="bilidock-job")
        self._events: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def submit(self, kind: str, payload: dict[str, Any], runner: Runner) -> dict[str, Any]:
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
        self.store.create_job(job)
        event = threading.Event()
        with self._lock:
            self._events[job_id] = event
        self._pool.submit(self._execute, job_id, kind, payload, runner, event)
        return self.store.get_job(job_id) or job

    def _execute(self, job_id: str, kind: str, payload: dict[str, Any], runner: Runner, event: threading.Event) -> None:
        ctx = JobContext(job_id=job_id, store=self.store, cancelled=event)
        self.store.update_job(job_id, status="running", stage="开始", progress=0.01)
        try:
            if event.is_set():
                raise JobCancelled()
            result = runner(ctx, payload) or {}
            with self._lock:
                if event.is_set():
                    raise JobCancelled()
                self.store.update_job(job_id, status="done", stage="完成", message="", progress=1.0, result=result)
        except JobCancelled:
            self.store.update_job(job_id, status="cancelled", stage="已取消", message="任务已取消")
        except Exception as exc:
            detail = str(exc) or exc.__class__.__name__
            self.store.update_job(
                job_id,
                status="error",
                stage="失败",
                message=detail[:1000],
                error=f"{detail}\n{traceback.format_exc(limit=4)}"[:4000],
            )
        finally:
            with self._lock:
                self._events.pop(job_id, None)

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            event = self._events.get(job_id)
            job = self.store.get_job(job_id)
            if not job:
                return False
            if job["status"] in ("done", "error", "cancelled"):
                return False
            if event:
                event.set()
            self.store.update_job(job_id, stage="正在取消")
            return True

    def shutdown(self) -> None:
        for event in list(self._events.values()):
            event.set()
        self._pool.shutdown(wait=False, cancel_futures=True)
