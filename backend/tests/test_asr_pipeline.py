from __future__ import annotations

import time
from pathlib import Path

from app.asr import engine as asr_engine
from app.asr.formats import Segment, Transcript
from app.asr.manager import AsrManager
from app.config import Settings
from app.jobs import JobManager
from app.media_token import BILIBILI_AUDIO_HOSTS
from app.store import Store


class FakeTranscriber:
    name = "fake-whisper"
    model_name = "tiny"

    def __init__(self, available: bool = True):
        self.available = available

    def is_available(self):
        return (True, "") if self.available else (False, "测试：引擎不可用")

    def transcribe(self, audio_path, options, progress=None):
        if progress:
            progress(0.5, "识别中")
        return Transcript(
            segments=[
                Segment(0.0, 0.5, "嗯"),
                Segment(0.6, 2.0, "这是测试字幕"),
                Segment(3.0, 6.0, "ASR pipeline works."),
            ],
            language="zh",
            language_probability=0.98,
            duration=6.0,
            provider=self.name,
            model="tiny",
        )


def _wait(store: Store, job_id: str, timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = store.get_job(job_id)
        if job and job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish: {store.get_job(job_id)}")


def test_asr_pipeline_upload(monkeypatch, tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        asr_provider="local",
        asr_model="tiny",
        asr_workers=1,
        ffmpeg_bin="ffmpeg",
    )
    settings.ensure_dirs()
    store = Store(settings.database_path)
    jobs = JobManager(store, max_workers=1)
    manager = AsrManager(settings, None, store, jobs)

    source = tmp_path / "input.mp3"
    source.write_bytes(b"fake-audio" * 300)
    extract_kwargs = {}

    monkeypatch.setattr(asr_engine, "create_transcriber", lambda _settings: FakeTranscriber())

    def fake_extract(src, dest, **kwargs):
        extract_kwargs.update(kwargs)
        Path(dest).write_bytes(b"a" * 4096)
        return Path(dest)

    monkeypatch.setattr(asr_engine, "extract_audio", fake_extract)
    monkeypatch.setattr(asr_engine, "probe_duration", lambda *a, **k: 6.0)

    job = manager.start(
        {
            "source": "upload",
            "audioPath": str(source),
            "title": "单元测试",
            "language": "zh",
        }
    )
    done = _wait(store, job["id"])
    assert done["status"] == "done", done
    assert extract_kwargs["require_audio_stream"] is True
    result = done["result"]
    assert result["segmentCount"] >= 1
    assert result["provider"] == "fake-whisper"
    assert result["duration"] == 6.0
    assert result["language"] == "zh"
    srt_path = Path(result["files"]["srt"])
    assert srt_path.exists()
    body = srt_path.read_text(encoding="utf-8")
    assert "-->" in body
    assert "这是测试字幕" in body
    assert result["subtitleUrls"]["vtt"].startswith("/api/asr/jobs/")
    assert not source.exists()


def test_bilibili_asr_allows_public_https_cdn_redirects(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path, asr_provider="local", asr_model="tiny", asr_workers=1)
    settings.ensure_dirs()
    store = Store(settings.database_path)
    jobs = JobManager(store, max_workers=1)
    manager = AsrManager(settings, None, store, jobs)
    extract_kwargs = {}

    async def fake_playurl(_manager, _bvid, _cid, _payload):
        return {
            "dash": True,
            "audios": [
                {"rawUrl": "https://upos-sz-mirrorhw.bilivideo.com/audio.m4a", "bandwidth": 128000, "label": "128K"}
            ],
        }

    def fake_extract(_src, dest, **kwargs):
        extract_kwargs.update(kwargs)
        Path(dest).write_bytes(b"a" * 4096)
        return Path(dest)

    monkeypatch.setattr(AsrManager, "_fetch_playurl", fake_playurl)
    monkeypatch.setattr(asr_engine, "create_transcriber", lambda _settings: FakeTranscriber())
    monkeypatch.setattr(asr_engine, "extract_audio", fake_extract)
    monkeypatch.setattr(asr_engine, "probe_duration", lambda *_args, **_kwargs: 6.0)

    try:
        job = manager.start(
            {
                "source": "bilibili",
                "bvid": "BV1test",
                "cid": 123,
                "title": "dynamic CDN test",
                "language": "zh",
                "skipSponsor": False,
            }
        )
        done = _wait(store, job["id"])
        assert done["status"] == "done", done
        assert extract_kwargs["allowed_hosts"] == BILIBILI_AUDIO_HOSTS
        assert extract_kwargs["allow_unlisted_https_redirects"] is False
        assert extract_kwargs["require_audio_stream"] is True
    finally:
        jobs.shutdown()


def test_bilibili_asr_falls_back_to_raw_backup_audio_url(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path, asr_provider="local", asr_model="tiny", asr_workers=1)
    settings.ensure_dirs()
    store = Store(settings.database_path)
    jobs = JobManager(store, max_workers=1)
    manager = AsrManager(settings, None, store, jobs)
    calls = []

    async def fake_playurl(_manager, _bvid, _cid, _payload):
        return {
            "dash": True,
            "duration": 4,
            "audios": [
                {
                    "rawUrl": "https://upos-sz-mirrorhw.bilivideo.com/primary.m4s",
                    "rawBackupUrls": ["https://upos-sz-mirrorbd.bilivideo.com/backup.m4s"],
                    "bandwidth": 128000,
                    "label": "128K",
                }
            ],
        }

    def fake_extract(src, dest, **kwargs):
        calls.append(src)
        if src.endswith("primary.m4s"):
            raise asr_engine.AudioExtractionError("primary CDN failed")
        Path(dest).write_bytes(b"a" * 4096)
        return Path(dest)

    monkeypatch.setattr(AsrManager, "_fetch_playurl", fake_playurl)
    monkeypatch.setattr(asr_engine, "create_transcriber", lambda _settings: FakeTranscriber())
    monkeypatch.setattr(asr_engine, "extract_audio", fake_extract)
    monkeypatch.setattr(asr_engine, "probe_duration", lambda *_args, **_kwargs: 4.0)
    try:
        job = manager.start({"source": "bilibili", "bvid": "BV1test", "cid": 123, "language": "zh"})
        done = _wait(store, job["id"])
        assert done["status"] == "done", done
        assert calls == [
            "https://upos-sz-mirrorhw.bilivideo.com/primary.m4s",
            "https://upos-sz-mirrorbd.bilivideo.com/backup.m4s",
        ]
    finally:
        jobs.shutdown()


def test_url_asr_keeps_allowed_initial_host_and_allows_https_cdn_redirects(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path, asr_provider="local", asr_model="tiny", asr_workers=1)
    settings.ensure_dirs()
    store = Store(settings.database_path)
    jobs = JobManager(store, max_workers=1)
    manager = AsrManager(settings, None, store, jobs)
    extract_kwargs = {}

    def fake_extract(_src, dest, **kwargs):
        extract_kwargs.update(kwargs)
        Path(dest).write_bytes(b"a" * 4096)
        return Path(dest)

    monkeypatch.setattr(asr_engine, "create_transcriber", lambda _settings: FakeTranscriber())
    monkeypatch.setattr(asr_engine, "extract_audio", fake_extract)
    monkeypatch.setattr(asr_engine, "probe_duration", lambda *_args, **_kwargs: 6.0)
    try:
        job = manager.start(
            {
                "source": "url",
                "url": "https://upos-sz-mirrorhw.bilivideo.com/audio.m4s",
                "title": "URL redirect test",
                "language": "zh",
            }
        )
        done = _wait(store, job["id"])
        assert done["status"] == "done", done
        assert extract_kwargs["allowed_hosts"] != BILIBILI_AUDIO_HOSTS
        assert extract_kwargs["allow_unlisted_https_redirects"] is True
    finally:
        jobs.shutdown()


def test_asr_pipeline_unavailable(monkeypatch, tmp_path):
    settings = Settings(data_dir=tmp_path, asr_provider="local")
    settings.ensure_dirs()
    store = Store(settings.database_path)
    jobs = JobManager(store, max_workers=1)
    manager = AsrManager(settings, None, store, jobs)
    monkeypatch.setattr(asr_engine, "create_transcriber", lambda _settings: FakeTranscriber(available=False))
    job = manager.start({"source": "upload", "audioPath": str(tmp_path / "x.mp3"), "title": "x"})
    done = _wait(store, job["id"])
    assert done["status"] == "error"
    assert "引擎不可用" in (done.get("message") or "")
