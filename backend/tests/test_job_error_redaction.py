from __future__ import annotations

import time

import httpx

from app.jobs import JobManager, error_summary


def _wait_finished(store, job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = store.get_job(job_id)
        if job and job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish: {store.get_job(job_id)}")


def _fail_job(app, kind: str) -> dict:
    def runner(ctx, payload):
        raise RuntimeError("boom")

    job = app.state.jobs.submit(kind, {}, runner)
    return _wait_finished(app.state.store, job["id"])


def _assert_redacted(text: str) -> None:
    assert text == "boom", f"接口应只回一行失败原因，实际：{text!r}"
    assert "Traceback" not in text
    assert "/app/backend" not in text


class TestErrorSummary:
    def test_keeps_first_line_only(self):
        raw = 'Traceback (most recent call last):\n  File "/app/backend/app/jobs.py", line 78\nRuntimeError: boom'
        assert error_summary(raw) == "Traceback (most recent call last):"

    def test_none_and_empty_become_empty_string(self):
        assert error_summary(None) == ""
        assert error_summary("") == ""

    def test_single_line_is_preserved(self):
        assert error_summary("ffmpeg 未安装") == "ffmpeg 未安装"

    def test_long_line_is_truncated(self):
        assert len(error_summary("错" * 900)) == 500


class TestJobErrorNotLeakedOverHttp:
    async def test_asr_job_endpoints_hide_traceback(self, app, api: httpx.AsyncClient):
        failed = _fail_job(app, "asr")

        assert "Traceback" in failed["error"]
        assert failed["error"].splitlines()[0] == "boom"

        one = await api.get(f"/api/asr/jobs/{failed['id']}")
        assert one.status_code == 200
        _assert_redacted(one.json()["error"])

        listed = await api.get("/api/asr/jobs")
        assert listed.status_code == 200
        item = next(j for j in listed.json()["items"] if j["id"] == failed["id"])
        _assert_redacted(item["error"])

    async def test_download_job_endpoints_hide_traceback(self, app, api: httpx.AsyncClient):
        failed = _fail_job(app, "download")
        assert "Traceback" in failed["error"]

        one = await api.get(f"/api/download/jobs/{failed['id']}")
        assert one.status_code == 200
        _assert_redacted(one.json()["error"])

        listed = await api.get("/api/download/jobs")
        assert listed.status_code == 200
        item = next(j for j in listed.json()["items"] if j["id"] == failed["id"])
        _assert_redacted(item["error"])

    def test_job_manager_still_records_traceback(self, store):
        manager = JobManager(store, max_workers=1)

        def runner(ctx, payload):
            raise ValueError("上游超时")

        try:
            job = manager.submit("asr", {}, runner)
            failed = _wait_finished(store, job["id"])
            assert "Traceback" in failed["error"]
            assert failed["error"].startswith("上游超时")
        finally:
            manager.shutdown()
