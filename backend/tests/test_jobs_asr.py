from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
import wave
from pathlib import Path

import httpx
import pytest

from app.asr import engine as asr_engine
from app.asr import llm
from app.asr.engine import (
    AudioExtractionError,
    _ffmpeg_path,
    _split_audio,
    create_transcriber,
    extract_audio,
    safe_download_to_temp,
)
from app.asr.formats import Segment, clip, merge_short, parse_srt, shift, to_srt, to_txt
from app.downloads import Downloads, _stream_output_args, safe_filename
from app.jobs import JobContext, JobManager
from app.media_token import BILIBILI_AUDIO_HOSTS


def wait_status(store, job_id: str, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = store.get_job(job_id)
        if job["status"] in ("done", "error", "cancelled"):
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish: {store.get_job(job_id)}")


class TestJobManager:
    def test_successful_job_records_result(self, store):
        manager = JobManager(store, max_workers=1)
        try:
            job = manager.submit("download", {"bvid": "BV1"}, lambda ctx, payload: {"ok": True})

            assert job["status"] in ("queued", "running", "done")
            assert job["kind"] == "download"
            done = wait_status(store, job["id"])
            assert done["status"] == "done"
            assert done["progress"] == pytest.approx(1.0)
            assert done["result"] == {"ok": True}
            assert done["payload"] == {"bvid": "BV1"}
        finally:
            manager.shutdown()

    def test_progress_and_message_are_persisted(self, store):
        manager = JobManager(store, max_workers=1)

        def runner(ctx: JobContext, payload):
            ctx.update(progress=0.5, stage="转写中", message="已处理一半")
            return {}

        try:
            job = manager.submit("asr", {}, runner)
            done = wait_status(store, job["id"])
            assert done["status"] == "done"
        finally:
            manager.shutdown()

    def test_progress_is_clamped(self, store):
        manager = JobManager(store, max_workers=1)

        def runner(ctx: JobContext, payload):
            ctx.update(progress=42)
            return {}

        try:
            job = manager.submit("asr", {}, runner)
            assert wait_status(store, job["id"])["status"] == "done"
            assert store.get_job(job["id"])["progress"] == pytest.approx(1.0)
        finally:
            manager.shutdown()

    def test_failure_is_captured(self, store):
        manager = JobManager(store, max_workers=1)

        def runner(ctx: JobContext, payload):
            raise RuntimeError("ffmpeg 挂了")

        try:
            job = manager.submit("download", {}, runner)
            failed = wait_status(store, job["id"])
            assert failed["status"] == "error"
            assert "ffmpeg 挂了" in failed["message"]
            assert "Traceback" in failed["error"]
        finally:
            manager.shutdown()

    def test_cancel_marks_job_cancelled(self, store):
        manager = JobManager(store, max_workers=1)

        def runner(ctx: JobContext, payload):
            for _ in range(500):
                ctx.check()
                time.sleep(0.01)
            return {}

        try:
            job = manager.submit("asr", {}, runner)
            time.sleep(0.05)
            assert manager.cancel(job["id"]) is True
            done = wait_status(store, job["id"])
            assert done["status"] == "cancelled"

            assert manager.cancel(job["id"]) is False
        finally:
            manager.shutdown()

    def test_queued_cancel_does_not_run_after_worker_is_released(self, store):
        manager = JobManager(store, max_workers=1)
        started = threading.Event()
        release = threading.Event()
        ran = threading.Event()

        def blocker(ctx: JobContext, payload):
            started.set()
            release.wait(2)
            return {}

        def queued(ctx: JobContext, payload):
            ran.set()
            return {}

        try:
            first = manager.submit("asr", {}, blocker)
            assert started.wait(1)
            second = manager.submit("asr", {}, queued)
            assert manager.cancel(second["id"]) is True
            release.set()
            assert wait_status(store, first["id"])["status"] == "done"
            assert wait_status(store, second["id"])["status"] == "cancelled"
            assert not ran.is_set()
            assert second["id"] not in manager._futures
        finally:
            release.set()
            manager.shutdown()

    def test_watchdog_marks_timeout_and_requests_runner_cancel(self, store):
        manager = JobManager(store, max_workers=1, timeout=0.05)
        stopped = threading.Event()

        def runner(ctx: JobContext, payload):
            try:
                while True:
                    ctx.check()
                    time.sleep(0.005)
            except Exception:
                stopped.set()
                raise

        try:
            job = manager.submit("asr", {}, runner)
            timed_out = wait_status(store, job["id"])
            assert timed_out["status"] == "error"
            assert timed_out["stage"] == "超时"
            assert timed_out["message"] == "任务超时"
            assert "timeout" in timed_out["error"]
            manager.shutdown()
            assert stopped.is_set()
        finally:
            manager.shutdown()

    def test_cancel_done_race_keeps_one_terminal_state(self, store):
        manager = JobManager(store, max_workers=1)
        started = threading.Event()
        release = threading.Event()

        def runner(ctx: JobContext, payload):
            started.set()
            release.wait(2)
            return {"ok": True}

        try:
            job = manager.submit("asr", {}, runner)
            assert started.wait(1)
            canceller = threading.Thread(target=manager.cancel, args=(job["id"],))
            canceller.start()
            release.set()
            canceller.join(1)
            final = wait_status(store, job["id"])
            assert final["status"] in {"done", "cancelled"}
            assert manager.cancel(job["id"]) is False
            if final["status"] == "done":
                assert final["result"] == {"ok": True}
        finally:
            release.set()
            manager.shutdown()

    def test_cancel_unknown_job_returns_false(self, store):
        manager = JobManager(store, max_workers=1)
        try:
            assert manager.cancel("does-not-exist") is False
        finally:
            manager.shutdown()

    def test_jobs_are_listed_by_kind_newest_first(self, store):
        manager = JobManager(store, max_workers=1)
        try:
            first = manager.submit("download", {}, lambda c, p: {})
            wait_status(store, first["id"])
            second = manager.submit("asr", {}, lambda c, p: {})
            wait_status(store, second["id"])
            downloads = store.list_jobs("download")
            asr_jobs = store.list_jobs("asr")
            assert [j["id"] for j in downloads] == [first["id"]]
            assert [j["id"] for j in asr_jobs] == [second["id"]]
        finally:
            manager.shutdown()


class TestDownloadHelpers:
    def test_safe_filename_strips_illegal_characters(self):
        assert safe_filename('a/b:c*d?"e"f<g>h|i') == "a_b_c_d_e_f_g_h_i"
        assert safe_filename("  多  个   空格  ") == "多 个 空格"
        assert safe_filename("") == "bilibili"

    def test_safe_filename_truncates(self):
        assert len(safe_filename("x" * 400)) <= 120

    @pytest.fixture()
    def downloads(self, settings, store, fake_bili):
        return Downloads(settings, fake_bili, store, JobManager(store, max_workers=1))

    def test_pick_streams_prefers_exact_quality(self, downloads):
        play = {
            "dash": True,
            "qualities": [{"id": 80, "rawUrl": "u80"}, {"id": 64, "rawUrl": "u64"}],
            "audios": [{"id": 30280, "bandwidth": 200}, {"id": 30232, "bandwidth": 100}],
        }
        video, audio = downloads._pick_streams(play, 64, None)
        assert video["id"] == 64
        assert audio["id"] == 30280

    def test_pick_streams_downgrades_when_quality_missing(self, downloads):
        play = {
            "dash": True,
            "qualities": [{"id": 80, "rawUrl": "u80"}, {"id": 32, "rawUrl": "u32"}],
            "audios": [],
        }
        video, audio = downloads._pick_streams(play, 112, None)
        assert video["id"] == 80
        assert audio is None

    def test_pick_streams_handles_durl_videos(self, downloads):
        play = {"dash": False, "durl": [{"rawUrl": "https://cdn/x.mp4", "url": "/media?u=x"}]}
        video, audio = downloads._pick_streams(play, 80, None)
        assert video["rawUrl"] == "https://cdn/x.mp4"
        assert audio is None

    def test_pick_streams_preserves_actual_durl_quality(self, downloads):
        play = {"dash": False, "durl": [{"rawUrl": "https://cdn/x.mp4", "url": "/media?u=x", "quality": 32}]}
        video, audio = downloads._pick_streams(play, 120, None)
        assert video["id"] == 32
        assert audio is None

    def test_pick_streams_errors_without_video(self, downloads):
        with pytest.raises(RuntimeError):
            downloads._pick_streams({"dash": True, "qualities": []}, 80, None)

    def test_pick_streams_selects_requested_audio(self, downloads):
        play = {
            "dash": True,
            "qualities": [{"id": 80, "rawUrl": "u80"}],
            "audios": [{"id": 30280, "bandwidth": 200}, {"id": 30216, "bandwidth": 50}],
        }
        _, audio = downloads._pick_streams(play, 80, 30216)
        assert audio["id"] == 30216

    def test_ffmpeg_headers_include_referer(self, downloads):
        headers = downloads._ffmpeg_headers()
        assert "Referer: https://www.bilibili.com/" in headers
        assert "User-Agent:" in headers
        assert "\r\n" in headers

    def test_video_only_mapping_discards_audio_from_muxed_source(self):
        args = _stream_output_args("vonly", merge_audio=False)
        assert args[:4] == ["-map", "0:v:0", "-an", "-c:v"]
        assert "0:a:0?" not in args

    def test_merged_mapping_uses_second_input_audio(self):
        assert _stream_output_args("merged", merge_audio=True) == [
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c",
            "copy",
            "-movflags",
            "+faststart",
        ]


class TestAsrFormats:
    def test_parse_srt_accepts_optional_hours(self):
        text = "1\n00:01,000 --> 00:03,500\nhello\n\n2\n01:00:00,000 --> 01:00:02,000\nworld\n"
        segments = parse_srt(text)
        assert len(segments) == 2
        assert segments[0].start == pytest.approx(1.0)
        assert segments[1].start == pytest.approx(3600.0)

    def test_shift_and_clip(self):
        segments = [Segment(0, 10, "a"), Segment(10, 20, "b"), Segment(20, 30, "c")]
        shifted = shift(segments, 5)
        assert shifted[0].start == pytest.approx(5)
        clipped = clip(segments, 5, 25)
        assert [s.text for s in clipped] == ["a", "b", "c"]

        inner = clip(segments, 12, 18)
        assert [s.text for s in inner] == ["b"]
        assert inner[0].start == pytest.approx(0.0)
        assert inner[0].end == pytest.approx(6.0)

    def test_merge_short_joins_fast_fragments(self):
        segments = [Segment(0, 1, "嗯"), Segment(1, 2, "好的")]
        merged = merge_short(segments)
        assert len(merged) == 1
        assert merged[0].text == "嗯好的"
        assert merged[0].end == pytest.approx(2)

    def test_to_srt_roundtrip(self):
        segments = [Segment(1.0, 2.5, "测试")]
        srt = to_srt(segments)
        assert "00:00:01,000 --> 00:00:02,500" in srt
        assert parse_srt(srt)[0].text == "测试"

    def test_to_txt_joins_cjk_without_spaces(self):
        text = to_txt([Segment(0, 1, "你"), Segment(1, 2, "好")])
        assert text == "你好\n"


class TestAsrHelpers:
    def test_bilibili_partner_redirect_keeps_fixed_referer(self):
        current = "https://upos-sz-mirrorhw.bilivideo.com/audio.m4a"
        target = "https://zz10.yirujs.com/audio.m4a"
        headers = {"Referer": "https://www.bilibili.com/", "User-Agent": "test"}

        redirected = asr_engine._headers_for_redirect(headers, current, target)

        assert "yirujs.com" in BILIBILI_AUDIO_HOSTS
        assert redirected["Referer"] == "https://www.bilibili.com/"
        assert redirected["User-Agent"] == "test"

    def test_safe_download_validates_redirects_and_closes_responses(self, monkeypatch):
        responses = {
            "https://media.example/start": (302, {"location": "/audio.mp3"}, b""),
            "https://media.example/audio.mp3": (200, {"content-length": "6"}, b"\x00\x01\x02abc"),
        }
        closed: list[bool] = []
        seen_headers: list[httpx.Headers] = []

        class FakeResponse:
            def __init__(self, status, headers, body):
                self.status_code = status
                self.headers = headers
                self.body = body

            def iter_bytes(self, chunk_size):
                for start in range(0, len(self.body), chunk_size):
                    yield self.body[start : start + chunk_size]

            def close(self):
                closed.append(True)

        class FakeClient:
            def build_request(self, method, url, headers=None):
                request = httpx.Request(method, url, headers=headers or {})
                seen_headers.append(request.headers)
                return request

            def send(self, request, stream=False):
                status, headers, body = responses[str(request.url)]
                return FakeResponse(status, headers, body)

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *args, **kwargs: "203.0.113.9")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *args, **kwargs: FakeClient())
        monkeypatch.setattr(asr_engine, "_require_audio_stream", lambda *_args, **_kwargs: None)
        path = safe_download_to_temp(
            "https://media.example/start",
            headers={"Referer": "https://www.bilibili.com/", "User-Agent": "test"},
            allowed_hosts=("media.example",),
            max_bytes=10,
        )
        try:
            assert path.read_bytes() == b"\x00\x01\x02abc"
            assert len(closed) == 2
            assert all(item["referer"] == "https://www.bilibili.com/" for item in seen_headers)
            assert all(item["user-agent"] == "test" for item in seen_headers)
        finally:
            path.unlink(missing_ok=True)

    def test_safe_download_allows_public_https_audio_cdn_redirect(self, monkeypatch):
        start = "https://media.example/audio.m4a"
        target = "https://edge-17.cdn.example/audio.m4a"
        responses = {
            start: (302, {"location": target}, b""),
            target: (200, {"content-length": "2", "content-type": "video/mp4"}, b"\x00a"),
        }
        requests = []

        class FakeResponse:
            def __init__(self, status, headers, body):
                self.status_code = status
                self.headers = headers
                self.body = body

            def iter_bytes(self, _chunk_size):
                yield self.body

            def close(self):
                return None

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, request, stream=False):
                url = str(request.url)
                requests.append(url)
                status, headers, body = responses[url]
                return FakeResponse(status, headers, body)

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        monkeypatch.setattr(asr_engine.shutil, "which", lambda _name: "/usr/bin/ffprobe")
        monkeypatch.setattr(
            asr_engine.subprocess,
            "run",
            lambda command, **_kwargs: subprocess.CompletedProcess(
                command,
                0,
                stdout='{"format":{"duration":"1"},"streams":[{"codec_type":"audio","codec_name":"aac","channels":1,"sample_rate":16000}]}',
                stderr="",
            ),
        )
        path = safe_download_to_temp(
            start,
            allowed_hosts=("media.example",),
            allow_unlisted_https_redirects=True,
            require_audio_stream=True,
        )
        try:
            assert path.read_bytes() == b"\x00a"
            assert requests == [start, target]
        finally:
            path.unlink(missing_ok=True)

    def test_safe_download_rejects_unlisted_redirect_by_default(self, monkeypatch):
        start = "https://upos-sz-mirrorhw.bilivideo.com/audio.m4a"
        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")

        class FakeResponse:
            status_code = 302
            headers = {"location": "https://edge-17.cdn.example/audio.m4a"}

            def close(self):
                return None

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        with pytest.raises(ValueError, match="允许列表"):
            safe_download_to_temp(start, allowed_hosts=("bilivideo.com",))

    def test_safe_download_strips_sensitive_headers_on_cross_origin_redirect(self, monkeypatch, tmp_path):
        start = "https://media.example/audio.m4a"
        target = "https://edge.cdn.example/audio.m4a"
        seen_headers = []

        class FakeResponse:
            def __init__(self, status, headers, body=b""):
                self.status_code = status
                self.headers = headers
                self.body = body

            def iter_bytes(self, _chunk_size):
                yield self.body

            def close(self):
                return None

        class FakeClient:
            def build_request(self, method, url, headers=None):
                request = httpx.Request(method, url, headers=headers or {})
                seen_headers.append(request.headers)
                return request

            def send(self, request, stream=False):
                if str(request.url) == start:
                    return FakeResponse(302, {"location": target})
                return FakeResponse(200, {"content-length": "3"}, b"\x00\x01\x02")

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        monkeypatch.setattr(asr_engine, "_require_audio_stream", lambda *_args, **_kwargs: None)
        path = safe_download_to_temp(
            start,
            headers={
                "Authorization": "Bearer secret",
                "Cookie": "sid=secret",
                "X-Api-Key": "secret",
                "Referer": "https://bilibili.example/?token=secret",
                "User-Agent": "test",
            },
            allowed_hosts=("media.example",),
            allow_unlisted_https_redirects=True,
        )
        path.unlink(missing_ok=True)
        assert "authorization" in seen_headers[0]
        assert "cookie" in seen_headers[0]
        assert "referer" in seen_headers[0]
        assert "user-agent" in seen_headers[1]
        assert all(key not in seen_headers[1] for key in ("authorization", "cookie", "x-api-key", "referer"))
        assert all("secret" not in str(item) for item in seen_headers[1:])

    def test_safe_download_keeps_fixed_bilibili_referer_for_partner_redirect(self, monkeypatch):
        start = "https://upos-sz-mirrorhw.bilivideo.com/audio.m4s"
        target = "https://zz12.yirujs.com/audio.m4s"
        seen_headers = []

        class FakeResponse:
            def __init__(self, status, headers, body=b"\x00binary!"):
                self.status_code = status
                self.headers = headers
                self.body = body

            def iter_bytes(self, _chunk_size):
                yield self.body

            def close(self):
                return None

        class FakeClient:
            def build_request(self, method, url, headers=None):
                request = httpx.Request(method, url, headers=headers or {})
                seen_headers.append(request.headers)
                return request

            def send(self, request, stream=False):
                if str(request.url) == start:
                    return FakeResponse(302, {"location": target}, b"")
                return FakeResponse(200, {"content-length": "8"})

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        path = safe_download_to_temp(
            start,
            headers={
                "Referer": "https://www.bilibili.com/",
                "Authorization": "Bearer secret",
                "Cookie": "sid=secret",
                "Origin": "https://www.bilibili.com",
                "User-Agent": "test",
            },
            allowed_hosts=("bilivideo.com", "yirujs.com"),
            require_audio_stream=False,
        )
        path.unlink(missing_ok=True)
        assert seen_headers[1]["referer"] == "https://www.bilibili.com/"
        assert seen_headers[1]["user-agent"] == "test"
        assert all(key not in seen_headers[1] for key in ("authorization", "cookie", "origin"))

    def test_safe_download_rejects_redirect_loop_before_extra_request(self, monkeypatch):
        requested = []
        closed = []

        class FakeResponse:
            status_code = 302
            headers = {"location": "/audio.m4a"}

            def close(self):
                closed.append(True)

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, request, stream=False):
                requested.append(str(request.url))
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        with pytest.raises(AudioExtractionError, match="重定向循环"):
            safe_download_to_temp(
                "https://media.example/audio.m4a",
                allowed_hosts=("media.example",),
                max_redirects=3,
                require_audio_stream=False,
            )
        assert requested == ["https://media.example/audio.m4a"]
        assert closed == [True]

    @pytest.mark.parametrize("status", [201, 202, 204, 205, 207, 300, 304, 401, 403, 404, 429, 500])
    def test_safe_download_rejects_noncanonical_http_status_without_reading_body(self, monkeypatch, status):
        iterated = []
        closed = []

        class FakeResponse:
            status_code = status
            headers = {}

            def iter_bytes(self, _chunk_size):
                iterated.append(True)
                yield b"secret body"

            def close(self):
                closed.append(True)

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        with pytest.raises(AudioExtractionError, match=f"HTTP {status}") as caught:
            safe_download_to_temp("https://media.example/audio.m4a", allowed_hosts=("media.example",))
        assert "secret body" not in str(caught.value)
        assert iterated == []
        assert closed == [True]

    def test_safe_download_accepts_complete_206_response(self, monkeypatch):
        body = b"\x00\x01complete audio"
        closed = []

        class FakeResponse:
            status_code = 206
            headers = {
                "content-length": str(len(body)),
                "content-range": f"bytes 0-{len(body) - 1}/{len(body)}",
            }

            def iter_bytes(self, _chunk_size):
                yield body

            def close(self):
                closed.append(True)

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        path = safe_download_to_temp(
            "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/a/b/c",
            allowed_hosts=("bilivideo.com",),
            require_audio_stream=False,
        )
        try:
            assert path.read_bytes() == body
        finally:
            path.unlink(missing_ok=True)
        assert closed == [True]

    def test_safe_download_accepts_complete_200_response_with_redundant_content_range(self, monkeypatch):
        body = b"\x00\x01complete mcdn audio"
        closed = []

        class FakeResponse:
            status_code = 200
            headers = {
                "content-length": str(len(body)),
                "content-range": f"bytes 0-{len(body) - 1}/{len(body)}",
            }

            def iter_bytes(self, _chunk_size):
                yield body

            def close(self):
                closed.append(True)

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        path = safe_download_to_temp(
            "https://xy222x73x154x180xy.mcdn.bilivideo.cn/audio.m4s",
            allowed_hosts=("bilivideo.cn",),
            require_audio_stream=False,
        )
        try:
            assert path.read_bytes() == body
        finally:
            path.unlink(missing_ok=True)
        assert closed == [True]

    @pytest.mark.parametrize("content_range", ["bytes 1-6/7", "bytes 0-5/7", "garbage"])
    def test_safe_download_rejects_partial_or_malformed_200_content_range(self, monkeypatch, content_range):
        body = b"partial"
        closed = []

        class FakeResponse:
            status_code = 200
            headers = {"content-length": str(len(body)), "content-range": content_range}

            def iter_bytes(self, _chunk_size):
                yield body

            def close(self):
                closed.append(True)

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        with pytest.raises(AudioExtractionError, match="冲突的范围"):
            safe_download_to_temp("https://media.example/audio.m4a", allowed_hosts=("media.example",))
        assert closed == [True]

    @pytest.mark.parametrize(
        "headers,body,expected",
        [
            ({}, b"partial", "不完整的范围"),
            ({"content-range": "bytes 1-6/7"}, b"partial", "不完整的范围"),
            ({"content-range": "bytes 0-5/7"}, b"partial", "不完整的范围"),
            ({"content-range": "bytes 0-6/7", "content-length": "6"}, b"partial", "不一致的范围长度"),
        ],
    )
    def test_safe_download_rejects_incomplete_206_response(self, monkeypatch, headers, body, expected):
        closed = []

        class FakeResponse:
            status_code = 206

            def __init__(self):
                self.headers = headers

            def iter_bytes(self, _chunk_size):
                yield body

            def close(self):
                closed.append(True)

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        with pytest.raises(AudioExtractionError, match=expected):
            safe_download_to_temp(
                "https://upos-sz-mirrorbd.bilivideo.com/upgcxcode/a/b/c",
                allowed_hosts=("bilivideo.com",),
                require_audio_stream=False,
            )
        assert closed == [True]

    @pytest.mark.parametrize(
        "headers,body,expected",
        [
            ({"content-length": "3"}, b"12", "长度与声明"),
            ({"content-length": "3"}, b"1234", "长度与声明"),
            ({"content-length": "nope"}, b"secret", "无效大小"),
            ({"content-length": "3", "transfer-encoding": "chunked"}, b"123", "冲突的长度"),
            ({"content-length": "3", "content-encoding": "gzip"}, b"123", "压缩音频"),
        ],
    )
    def test_safe_download_rejects_ambiguous_or_inconsistent_response_headers(
        self, monkeypatch, headers, body, expected
    ):
        iterated = []
        closed = []

        class FakeResponse:
            status_code = 200

            def __init__(self):
                self.headers = headers

            def iter_bytes(self, _chunk_size):
                iterated.append(True)
                yield body

            def close(self):
                closed.append(True)

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        with pytest.raises(AudioExtractionError, match=expected):
            safe_download_to_temp(
                "https://media.example/audio.m4a",
                allowed_hosts=("media.example",),
                require_audio_stream=False,
            )
        assert closed == [True]

    def test_safe_download_sets_identity_encoding_and_blocks_framing_headers(self, monkeypatch):
        body = b"\x00binary"
        seen_headers = []

        class FakeResponse:
            status_code = 200
            headers = {"content-length": str(len(body))}

            def iter_bytes(self, _chunk_size):
                yield body

            def close(self):
                return None

        class FakeClient:
            def build_request(self, method, url, headers=None):
                request = httpx.Request(method, url, headers=headers or {})
                seen_headers.append(request.headers)
                return request

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        path = safe_download_to_temp(
            "https://upos-sz-mirrorbd.bilivideo.com/upgcxcode/a/b/c",
            headers={"Host": "attacker.example", "Content-Length": "999", "Transfer-Encoding": "chunked"},
            allowed_hosts=("bilivideo.com",),
            require_audio_stream=False,
        )
        path.unlink(missing_ok=True)
        assert seen_headers[0]["accept-encoding"] == "identity"
        assert seen_headers[0]["host"] == "upos-sz-mirrorbd.bilivideo.com"
        assert all(key not in seen_headers[0] for key in ("content-length", "transfer-encoding"))

    def test_safe_download_rejects_http_in_dynamic_redirect_mode(self, monkeypatch):
        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")

        class FakeResponse:
            status_code = 302
            headers = {"location": "http://cdn.example/audio.m4a"}

            def close(self):
                return None

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        with pytest.raises(ValueError, match="只允许 HTTPS"):
            safe_download_to_temp(
                "https://media.example/audio.m4a",
                allowed_hosts=("media.example",),
                allow_unlisted_https_redirects=True,
            )

    def test_safe_download_rejects_nonstandard_https_redirect_port(self, monkeypatch):
        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")

        class FakeResponse:
            status_code = 302
            headers = {"location": "https://edge.cdn.example:8443/audio.m4a"}

            def close(self):
                return None

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        with pytest.raises(ValueError, match="443 端口"):
            safe_download_to_temp(
                "https://media.example/audio.m4a",
                allowed_hosts=("media.example",),
                allow_unlisted_https_redirects=True,
            )

    @pytest.mark.parametrize(
        "body,content_type",
        [
            (b"#EXTM3U\n#EXTINF:4,\nhttps://cdn.example/segment.ts\n", None),
            (b"\xef\xbb\xbf \t#EXTM3U\n#EXTINF:4,\nsegment.ts\n", "video/mp4"),
            (b"<?xml version='1.0'?>\n<MPD><Period/></MPD>", "application/octet-stream"),
            (b"<!-- MPD comment -->\n<MPD><Period/></MPD>", "audio/mp4"),
            ("<MPD><Period/></MPD>".encode("utf-16"), "application/octet-stream"),
            (b"<!doctype html><html>login required</html>", "text/html"),
            (b"{broken json response with an upstream error", "audio/mp4"),
            (b"[broken json response with an upstream error", None),
            (b"ffconcat version 1.0\nfile https://cdn.example/segment.ts\n", "application/octet-stream"),
            (b"[playlist]\nFile1=https://cdn.example/audio.mp3\n", "audio/mpeg"),
            (b"Error: upstream returned no audio track\n", None),
            (b"err", "audio/mpeg"),
            (b"OK", None),
            ("Error: denied".encode("utf-16-le"), "application/octet-stream"),
            (b"\xff\xd8\xff\xe0JPEG", "audio/mpeg"),
            (b"\x89PNG\r\n\x1a\n", "audio/mp4"),
            (b"GIF89a", "application/octet-stream"),
            (b"RIFF\x00\x00\x00\x00WEBP", "audio/webm"),
            (b"PK\x03\x04archive", "audio/mpeg"),
            (b"\x1f\x8bcompressed", "audio/mpeg"),
        ],
    )
    def test_safe_download_rejects_manifest_or_text_before_probe(self, monkeypatch, tmp_path, body, content_type):
        monkeypatch.setattr(asr_engine.tempfile, "tempdir", str(tmp_path))
        probe_calls = []
        monkeypatch.setattr(asr_engine.subprocess, "run", lambda *args, **kwargs: probe_calls.append(args))

        class FakeResponse:
            def __init__(self):
                self.status_code = 200
                self.headers = {"content-type": content_type} if content_type else {}

            def iter_bytes(self, _chunk_size):
                yield body

            def close(self):
                return None

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        with pytest.raises(AudioExtractionError, match="媒体清单或文本内容"):
            safe_download_to_temp(
                "https://media.example/stream.m3u8",
                allowed_hosts=("media.example",),
                allow_unlisted_https_redirects=True,
                require_audio_stream=True,
            )
        assert list(tmp_path.iterdir()) == []
        assert probe_calls == []

    def test_safe_download_accepts_binary_audio_with_mismatched_mime(self, monkeypatch):
        body = b"ID3" + b"\x00" * 32

        class FakeResponse:
            status_code = 200
            headers = {"content-length": str(len(body)), "content-type": "text/plain"}

            def iter_bytes(self, _chunk_size):
                yield body

            def close(self):
                return None

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, _request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *_args, **_kwargs: "93.184.216.34")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *_args, **_kwargs: FakeClient())
        path = safe_download_to_temp(
            "https://media.example/audio.mp3",
            allowed_hosts=("media.example",),
            require_audio_stream=False,
        )
        try:
            assert path.read_bytes() == body
        finally:
            path.unlink(missing_ok=True)

    def test_extract_audio_rejects_local_hls_before_launching_tools(self, monkeypatch, tmp_path):
        playlist = tmp_path / "stream.m3u8"
        playlist.write_bytes(b"\xef\xbb\xbf  #EXTM3U\n#EXTINF:4,\nsegment.ts\n")
        monkeypatch.setattr(asr_engine, "_ffmpeg_path", lambda _bin: pytest.fail("ffmpeg must not launch"))
        monkeypatch.setattr(
            asr_engine.subprocess, "run", lambda *args, **kwargs: pytest.fail("ffprobe must not launch")
        )
        with pytest.raises(AudioExtractionError, match="媒体清单或文本内容"):
            asr_engine.extract_audio(playlist, tmp_path / "out.mp3")

    @pytest.mark.parametrize(
        "streams",
        [
            [],
            [{"codec_type": "video"}],
            [{"codec_type": "subtitle"}],
            [{"codec_type": "data"}],
            [{"codec_type": "attachment"}],
        ],
        ids=["empty", "video-only", "subtitle-only", "data-only", "attachment-only"],
    )
    def test_audio_probe_rejects_stream_sets_without_audio(self, monkeypatch, tmp_path, streams):
        monkeypatch.setattr(asr_engine.shutil, "which", lambda _name: "/usr/bin/ffprobe")
        monkeypatch.setattr(
            asr_engine.subprocess,
            "run",
            lambda command, **_kwargs: subprocess.CompletedProcess(
                command, 0, stdout=json.dumps({"format": {"duration": "1"}, "streams": streams}), stderr=""
            ),
        )
        with pytest.raises(AudioExtractionError, match="不含音频流"):
            asr_engine._require_audio_stream(tmp_path / "silent.mp4", "ffprobe")

    def test_extract_audio_rejects_uploaded_video_without_audio_before_ffmpeg(self, monkeypatch, tmp_path):
        video = tmp_path / "silent.mp4"
        video.write_bytes(b"video\x00bytes")
        monkeypatch.setattr(asr_engine.shutil, "which", lambda _name: "/usr/bin/ffprobe")
        monkeypatch.setattr(
            asr_engine.subprocess,
            "run",
            lambda command, **_kwargs: subprocess.CompletedProcess(
                command, 0, stdout='{"format":{"duration":"1"},"streams":[{"codec_type":"video"}]}', stderr=""
            ),
        )
        monkeypatch.setattr(asr_engine, "_ffmpeg_path", lambda _bin: pytest.fail("ffmpeg must not launch"))
        with pytest.raises(AudioExtractionError, match="不含音频流"):
            extract_audio(video, tmp_path / "out.mp3", require_audio_stream=True)

    @pytest.mark.parametrize(
        "streams",
        [
            [{"codec_type": "audio", "codec_name": "aac", "channels": 1, "sample_rate": 16000}],
            [
                {"codec_type": "video"},
                {"codec_type": "audio", "codec_name": "aac", "channels": 1, "sample_rate": 16000},
            ],
            [
                {"codec_type": "video", "disposition": {"attached_pic": 1}},
                {"codec_type": "audio", "codec_name": "aac", "channels": 1, "sample_rate": 16000},
            ],
        ],
        ids=["audio-only", "audio-video-container", "cover-art-plus-audio"],
    )
    def test_audio_probe_accepts_audio_stream_regardless_of_other_streams(self, monkeypatch, tmp_path, streams):
        monkeypatch.setattr(asr_engine.shutil, "which", lambda _name: "/usr/bin/ffprobe")
        monkeypatch.setattr(
            asr_engine.subprocess,
            "run",
            lambda command, **_kwargs: subprocess.CompletedProcess(
                command, 0, stdout=json.dumps({"format": {"duration": "1"}, "streams": streams}), stderr=""
            ),
        )
        asr_engine._require_audio_stream(tmp_path / "audio.m4a", "ffprobe")

    def test_audio_probe_command_does_not_use_ffmpeg_only_nostdin_flag(self, monkeypatch, tmp_path):
        commands = []
        kwargs_seen = []
        monkeypatch.setattr(asr_engine.shutil, "which", lambda _name: "/usr/bin/ffprobe")

        def fake_run(command, **kwargs):
            commands.append(command)
            kwargs_seen.append(kwargs)
            return subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps(
                    {
                        "format": {"duration": "1"},
                        "streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 1, "sample_rate": 16000}],
                    }
                ),
                stderr="",
            )

        monkeypatch.setattr(asr_engine.subprocess, "run", fake_run)
        asr_engine._require_audio_stream(tmp_path / "audio.m4a", "ffprobe")
        assert "-nostdin" not in commands[0]
        assert commands[0][commands[0].index("-protocol_whitelist") + 1] == "file,pipe"
        assert kwargs_seen[0]["stdin"] is subprocess.DEVNULL

    @pytest.mark.parametrize("duration", ["0", "N/A", None])
    def test_audio_probe_accepts_fragmented_media_without_total_duration(self, monkeypatch, tmp_path, duration):
        monkeypatch.setattr(asr_engine.shutil, "which", lambda _name: "/usr/bin/ffprobe")
        format_info = {} if duration is None else {"duration": duration}
        monkeypatch.setattr(
            asr_engine.subprocess,
            "run",
            lambda command, **_kwargs: subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps(
                    {
                        "format": format_info,
                        "streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": 44100}],
                    }
                ),
                stderr="",
            ),
        )
        asr_engine._require_audio_stream(tmp_path / "fragmented.m4s", "ffprobe")

    @pytest.mark.parametrize(
        "duration,expected",
        [("nan", "时长无效"), ("inf", "时长无效"), ("-1", "时长无效"), ("172801", "时长超过")],
    )
    def test_audio_probe_rejects_invalid_or_excessive_duration(self, monkeypatch, tmp_path, duration, expected):
        monkeypatch.setattr(asr_engine.shutil, "which", lambda _name: "/usr/bin/ffprobe")
        monkeypatch.setattr(
            asr_engine.subprocess,
            "run",
            lambda command, **_kwargs: subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps(
                    {
                        "format": {"duration": duration},
                        "streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 1, "sample_rate": 16000}],
                    }
                ),
                stderr="",
            ),
        )
        with pytest.raises(AudioExtractionError, match=expected):
            asr_engine._require_audio_stream(tmp_path / "audio.m4a", "ffprobe")

    def test_audio_probe_rejects_unknown_or_invalid_audio_stream(self, monkeypatch, tmp_path):
        monkeypatch.setattr(asr_engine.shutil, "which", lambda _name: "/usr/bin/ffprobe")
        monkeypatch.setattr(
            asr_engine.subprocess,
            "run",
            lambda command, **_kwargs: subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps(
                    {
                        "format": {"duration": "1"},
                        "streams": [{"codec_type": "audio", "codec_name": "unknown", "channels": 0}],
                    }
                ),
                stderr="",
            ),
        )
        with pytest.raises(AudioExtractionError, match="不含音频流"):
            asr_engine._require_audio_stream(tmp_path / "audio.m4a", "ffprobe")

    @pytest.mark.parametrize("value", ["nan", "inf", "-inf", "1.5"])
    def test_audio_probe_rejects_nonfinite_or_fractional_audio_properties(self, monkeypatch, tmp_path, value):
        monkeypatch.setattr(asr_engine.shutil, "which", lambda _name: "/usr/bin/ffprobe")
        monkeypatch.setattr(
            asr_engine.subprocess,
            "run",
            lambda command, **_kwargs: subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps(
                    {
                        "format": {"duration": "1"},
                        "streams": [
                            {"codec_type": "audio", "codec_name": "aac", "channels": value, "sample_rate": 16000}
                        ],
                    }
                ),
                stderr="",
            ),
        )
        with pytest.raises(AudioExtractionError, match="不含音频流"):
            asr_engine._require_audio_stream(tmp_path / "audio.m4s", "ffprobe")

    def test_real_ffprobe_accepts_one_second_wav_when_available(self, tmp_path):
        probe = asr_engine.shutil.which("ffprobe")
        if not probe:
            pytest.skip("ffprobe not installed")
        path = tmp_path / "one-second.wav"
        with wave.open(str(path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)
            output.writeframes(b"\x00\x00" * 16000)
        asr_engine._require_audio_stream(path, probe)

    def test_safe_download_rejects_oversized_response_and_cleans_temp(self, monkeypatch):
        closed: list[bool] = []

        class FakeResponse:
            status_code = 200
            headers = {}

            def iter_bytes(self, chunk_size):
                yield b"0123456789a"

            def close(self):
                closed.append(True)

        class FakeClient:
            def build_request(self, method, url, headers=None):
                return httpx.Request(method, url, headers=headers or {})

            def send(self, request, stream=False):
                return FakeResponse()

            def close(self):
                return None

        monkeypatch.setattr(asr_engine, "_resolve_public_ip", lambda *args, **kwargs: "203.0.113.9")
        monkeypatch.setattr(asr_engine, "_download_client", lambda *args, **kwargs: FakeClient())
        with pytest.raises(AudioExtractionError, match="大小限制"):
            safe_download_to_temp(
                "https://media.example/audio.mp3",
                allowed_hosts=("media.example",),
                max_bytes=10,
            )
        assert closed == [True]

    def test_safe_download_rejects_dns_rebinding_to_private_address(self, monkeypatch):
        monkeypatch.setattr(
            asr_engine.socket,
            "getaddrinfo",
            lambda host, port, *args, **kwargs: [
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.0.0.8", port))
            ],
        )
        with pytest.raises(ValueError, match="本地或保留"):
            asr_engine._resolve_public_ip("media.example", 443, timeout=1)

    def test_safe_download_rejects_mixed_public_and_private_dns_answers(self, monkeypatch):
        monkeypatch.setattr(
            asr_engine.socket,
            "getaddrinfo",
            lambda host, port, *args, **kwargs: [
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", port)),
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.0.0.8", port)),
            ],
        )
        with pytest.raises(ValueError, match="本地或保留"):
            asr_engine._resolve_public_ip("media.example", 443, timeout=1)

    def test_pinned_transport_fails_closed_for_host_mismatch(self):
        transport = asr_engine._PinnedHostTransport("media.example", "93.184.216.34")
        try:
            connected_hosts = []
            transport._pool._network_backend._backend.connect_tcp = lambda host, *_args, **_kwargs: (
                connected_hosts.append(host)
            )
            transport._pool._network_backend.connect_tcp(host="media.example", port=443)
            assert connected_hosts == ["93.184.216.34"]
            with pytest.raises(OSError, match="未固定"):
                transport._pool._network_backend.connect_tcp(host="other.example", port=443)
            with pytest.raises(OSError, match="Unix socket"):
                transport._pool._network_backend.connect_unix_socket(path="/tmp/socket")
        finally:
            transport.close()

    def test_extract_audio_rejects_non_http_url_schemes(self, tmp_path):
        with pytest.raises(AudioExtractionError, match="只支持本地文件或 HTTP"):
            extract_audio("file:///etc/passwd", tmp_path / "out.mp3")

    def test_extract_audio_never_passes_remote_url_to_ffmpeg(self, monkeypatch, tmp_path):
        source_url = "https://media.example/audio.mp3"
        downloaded = tmp_path / "download.mp3"
        downloaded.write_bytes(b"input")
        commands = []

        monkeypatch.setattr(asr_engine, "safe_download_to_temp", lambda *args, **kwargs: downloaded)
        monkeypatch.setattr(asr_engine, "_require_audio_stream", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(asr_engine, "_ffmpeg_path", lambda value: "ffmpeg")

        def fake_run(command, **kwargs):
            commands.append(command)
            Path(command[-1]).write_bytes(b"a" * 2048)
            return subprocess.CompletedProcess(command, 0, "", "")

        monkeypatch.setattr(asr_engine.subprocess, "run", fake_run)
        output = extract_audio(source_url, tmp_path / "output.mp3")
        assert output.exists()
        assert source_url not in commands[0]
        assert str(downloaded) in commands[0]
        assert commands[0][commands[0].index("-protocol_whitelist") + 1] == "file,pipe"
        assert not downloaded.exists()

    def test_split_audio_requires_ffmpeg(self, tmp_path):
        with pytest.raises(AudioExtractionError):
            _split_audio(tmp_path / "missing.mp3", tmp_path, "definitely-not-ffmpeg", 600)

    def test_ffmpeg_path_falls_back_to_existing_file(self, tmp_path):
        binary = tmp_path / "ffmpeg"
        binary.write_text("#!/bin/sh")
        assert _ffmpeg_path(str(binary)) == str(binary)

    def test_create_transcriber_rejects_disabled_provider(self, settings):
        settings.asr_provider = "none"
        from app.asr.engine import TranscribeError

        with pytest.raises(TranscribeError):
            create_transcriber(settings)

    @pytest.mark.parametrize(
        "provider,expected",
        [("local", "SherpaTranscriber"), ("openai", "OpenAICompatibleTranscriber")],
    )
    def test_create_transcriber_selects_engine(self, settings, provider, expected):
        settings.asr_provider = provider
        assert type(create_transcriber(settings)).__name__ == expected


class TestLlmParsing:
    def test_extract_json_plain(self):
        assert llm._extract_json('["a","b"]') == ["a", "b"]

    def test_extract_json_strips_markdown_fence(self):
        fenced = chr(96) * 3 + "json\n[1, 2]\n" + chr(96) * 3
        assert llm._extract_json(fenced) == [1, 2]

    def test_extract_json_recovers_from_chatter(self):
        assert llm._extract_json('好的，结果如下：\n{"a": 1}\n希望有帮助') == {"a": 1}

    def test_extract_json_raises_on_garbage(self):
        with pytest.raises(llm.LlmError):
            llm._extract_json("完全不是 JSON")

    def test_summary_prompt_budget(self):
        assert llm.MAX_SUMMARY_CHARS >= 4000


class TestAsrUploadValidation:
    @pytest.mark.parametrize("name", ["demo.mp3", "demo.m4a", "demo.wav", "demo.flac", "demo.mp4", "demo.mkv"])
    def test_supported_suffixes(self, name):
        from app.routers.asr_api import ALLOWED_UPLOAD_SUFFIXES

        assert Path(name).suffix.lower() in ALLOWED_UPLOAD_SUFFIXES
