from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest

from app import downloads as downloads_module
from app.downloads import Downloads
from app.jobs import JobCancelled, JobContext
from app.url_security import UnsafeUrl


class FakeStore:
    def __init__(self) -> None:
        self.updates: list[dict[str, object]] = []

    def update_job(self, _job_id: str, **fields) -> None:
        self.updates.append(fields)

    def get(self, _key: str):
        return None


class FakeProc:
    def __init__(self, code: int = 0, stderr: bytes = b"") -> None:
        self.code = code
        self.killed = False
        self.stderr = SimpleNamespace(read=lambda: stderr)

    def poll(self) -> int:
        return self.code

    def kill(self) -> None:
        self.killed = True


class FakePopen:
    def __init__(self, cmd: list[str], lines: list[str], code: int = 0) -> None:
        self.cmd = cmd
        self.stdout = iter(lines)
        self.stderr = None
        self.returncode = code

    def wait(self) -> int:
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


class FakeSubprocess:
    PIPE = -1
    STDOUT = -2
    DEVNULL = -3

    def __init__(self, popen) -> None:
        self.Popen = popen

    def run(self, *_args, **_kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout='{"streams":[{"codec_type":"video","duration":"10"},{"codec_type":"audio","duration":"10"}],"format":{"duration":"10"}}',
        )


class FakeRangeResponse:
    def __init__(self, status: int, headers: dict[str, str], body: bytes):
        self.status_code = status
        self.headers = headers
        self.body = body

    async def aiter_bytes(self, _chunk_size: int):
        yield self.body

    async def aclose(self):
        return None


class FakeRangeServer:
    def __init__(
        self,
        body: bytes,
        *,
        ignore_range: bool = False,
        fail_ranges: set[tuple[int, int]] | None = None,
        early_ranges: set[tuple[int, int]] | None = None,
    ):
        self.body = body
        self.ignore_range = ignore_range
        self.fail_ranges = set(fail_ranges or ())
        self.early_ranges = set(early_ranges or ())
        self.requests: list[tuple[int, int] | None] = []

    def response(self, request: httpx.Request) -> FakeRangeResponse:
        value = request.headers.get("Range")
        if value and not self.ignore_range:
            raw = value.removeprefix("bytes=")
            start_text, end_text = raw.split("-", 1)
            start, end = int(start_text), int(end_text)
            self.requests.append((start, end))
            if (start, end) in self.fail_ranges:
                raise RuntimeError("fake CDN failure")
            data = self.body[start : end + 1]
            if (start, end) in self.early_ranges:
                data = data[:-1]
            headers = {
                "content-range": f"bytes {start}-{end}/{len(self.body)}",
                "content-length": str(end - start + 1),
            }
            return FakeRangeResponse(206, headers, data)
        self.requests.append(None)
        return FakeRangeResponse(200, {"content-length": str(len(self.body))}, self.body)


class FakeRangeClient:
    def __init__(self, server: FakeRangeServer):
        self.server = server

    async def aclose(self):
        return None

    def build_request(self, method, url, headers=None):
        return httpx.Request(method, url, headers=headers or {})

    async def send(self, request, *, stream):
        assert stream is True
        return self.server.response(request)


class FakeCastService:
    def __init__(
        self,
        workdir: Path,
        qn: int = 80,
        label: str = "1080P 高清",
        duration: int = 120,
        code: int = 0,
    ) -> None:
        self.workdir = workdir
        self.qn = qn
        self.label = label
        self.duration = duration
        self.code = code
        self.client = None
        self.ensured: list[tuple[str, int, int]] = []

    def isolated(self, client=None, tag: str = "") -> FakeCastService:
        self.client = client
        self.tag = tag
        return self

    async def ensure(self, bvid: str, cid: int, qn: int, **kwargs) -> dict:
        self.ensured.append((bvid, cid, qn))
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "index.m3u8").write_text(
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:4\n"
            "#EXTINF:4.0,\nseg00000.ts\n#EXTINF:4.0,\nseg00001.ts\n#EXT-X-ENDLIST\n",
            encoding="utf-8",
        )
        (self.workdir / "seg00000.ts").write_bytes(b"0" * 32)
        (self.workdir / "seg00001.ts").write_bytes(b"1" * 32)
        return {
            "key": f"{bvid}.{cid}.{qn}",
            "dir": self.workdir,
            "proc": FakeProc(self.code),
            "qn": self.qn,
            "label": self.label,
            "duration": self.duration,
        }


@pytest.fixture()
def ctx():
    return SimpleNamespace(
        job_id="job-1",
        store=FakeStore(),
        update=lambda **kwargs: None,
        check=lambda: None,
        cancelled=threading.Event(),
    )


@pytest.fixture()
def offline(monkeypatch):
    @asynccontextmanager
    async def fake_session(_settings, _store):
        yield object()

    monkeypatch.setattr("app.bili.session.bili_session", fake_session)
    return fake_session


def install_ffmpeg(monkeypatch, lines: list[str] | None = None, code: int = 0) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_popen(cmd, **_kwargs):
        calls.append(list(cmd))
        if code == 0:
            Path(cmd[-1]).write_bytes(b"0" * 4096)
        return FakePopen(list(cmd), lines if lines is not None else ["out_time_ms=4000000", "progress=end"], code)

    monkeypatch.setattr(downloads_module, "subprocess", FakeSubprocess(fake_popen))
    return calls


@pytest.mark.asyncio
async def test_external_download_validates_redirects_closes_responses_and_strips_credentials(monkeypatch, tmp_path):
    responses = {
        "https://upos-sz.bilivideo.com/start": (302, {"location": "/video.mp4"}, b""),
        "https://upos-sz.bilivideo.com/video.mp4": (200, {"content-length": "6"}, b"video!"),
    }
    requests: list[httpx.Request] = []
    validated: list[tuple[str, tuple[str, ...] | None]] = []
    pinned: list[tuple[str, str, float]] = []
    closed: list[str] = []

    async def fake_resolve(url, *, allowed_hosts=None, **_kwargs):
        validated.append((url, allowed_hosts))
        return urlsplit(url), "93.184.216.34"

    class FakeResponse:
        def __init__(self, url, status, headers, body):
            self.url = url
            self.status_code = status
            self.headers = headers
            self.body = body

        async def aiter_bytes(self, _chunk_size):
            yield self.body

        async def aclose(self):
            closed.append(self.url)

    class FakeClient:
        async def aclose(self):
            return None

        def build_request(self, method, url, headers=None):
            request = httpx.Request(method, url, headers=headers or {})
            # Simulate a client cookie jar and a caller that tried to add Origin.
            request.headers["Cookie"] = "SESSDATA=secret"
            request.headers["Origin"] = "https://www.bilibili.com"
            requests.append(request)
            return request

        async def send(self, request, *, stream):
            assert stream is True
            status, headers, body = responses[str(request.url)]
            return FakeResponse(str(request.url), status, headers, body)

    def fake_pinned(parts, ip, timeout):
        pinned.append((parts.hostname or "", ip, timeout))
        return FakeClient()

    monkeypatch.setattr(downloads_module, "resolve_public_host", fake_resolve)
    monkeypatch.setattr(downloads_module, "_pinned_client", fake_pinned)
    target = tmp_path / "video.mp4"
    size = await downloads_module._download_external_file(
        "https://upos-sz.bilivideo.com/start",
        target,
        headers={
            "Referer": "https://www.bilibili.com/",
            "User-Agent": "test-agent",
            "Cookie": "caller-cookie",
            "Origin": "https://evil.example",
        },
        max_bytes=10,
    )

    assert size == 6
    assert target.read_bytes() == b"video!"
    assert [url for url, _ in validated] == list(responses)
    assert all(hosts is None for _, hosts in validated)
    assert [ip for _, ip, _ in pinned] == ["93.184.216.34"] * len(responses)
    assert closed == list(responses)
    for request in requests:
        assert request.headers.get("Referer") == "https://www.bilibili.com/"
        assert request.headers.get("User-Agent") == "test-agent"
        assert "cookie" not in request.headers
        assert "origin" not in request.headers


@pytest.mark.asyncio
async def test_external_download_rejects_untrusted_redirect_before_request(monkeypatch, tmp_path):
    start_url = "https://upos-sz.bilivideo.com/start"
    target_url = "https://attacker.example/video.mp4"
    validated: list[str] = []
    requested: list[str] = []
    closed: list[str] = []

    async def fake_resolve(url, *, allowed_hosts=None, **_kwargs):
        assert allowed_hosts == downloads_module.ALLOWED_MEDIA_HOSTS
        validated.append(url)
        if url == target_url:
            raise UnsafeUrl("目标域名不在允许列表中")
        return urlsplit(url), "93.184.216.34"

    class FakeResponse:
        status_code = 302
        headers = {"location": target_url}

        async def aclose(self):
            closed.append(start_url)

    class FakeClient:
        async def aclose(self):
            return None

        def build_request(self, method, url, headers=None):
            return httpx.Request(method, url, headers=headers or {})

        async def send(self, request, *, stream):
            assert stream is True
            requested.append(str(request.url))
            return FakeResponse()

    monkeypatch.setattr(downloads_module, "resolve_public_host", fake_resolve)
    monkeypatch.setattr(downloads_module, "_pinned_client", lambda *_args: FakeClient())
    with pytest.raises(UnsafeUrl, match="允许列表"):
        await downloads_module._download_external_file(start_url, tmp_path / "blocked.mp4")

    assert validated == [start_url, target_url]
    assert requested == [start_url]
    assert closed == [start_url]


@pytest.mark.asyncio
async def test_external_download_enforces_redirect_limit(monkeypatch, tmp_path):
    urls = [
        "https://upos-sz.bilivideo.com/start",
        "https://upos-sz.bilivideo.com/second",
        "https://upos-sz.bilivideo.com/third",
    ]
    requested: list[str] = []
    closed: list[str] = []

    async def allow_test_url(url, *, allowed_hosts=None, **_kwargs):
        assert allowed_hosts == downloads_module.ALLOWED_MEDIA_HOSTS
        return urlsplit(url), "93.184.216.34"

    class FakeResponse:
        status_code = 302

        def __init__(self, url):
            self.url = url
            self.headers = {"location": urls[requested.index(url) + 1]}

        async def aclose(self):
            closed.append(self.url)

    class FakeClient:
        async def aclose(self):
            return None

        def build_request(self, method, url, headers=None):
            return httpx.Request(method, url, headers=headers or {})

        async def send(self, request, *, stream):
            assert stream is True
            url = str(request.url)
            requested.append(url)
            return FakeResponse(url)

    monkeypatch.setattr(downloads_module, "resolve_public_host", allow_test_url)
    monkeypatch.setattr(downloads_module, "_pinned_client", lambda *_args: FakeClient())
    with pytest.raises(RuntimeError, match="重定向次数过多"):
        await downloads_module._download_external_file(urls[0], tmp_path / "too-many.mp4", max_redirects=1)

    assert requested == urls[:2]
    assert closed == urls[:2]


@pytest.mark.asyncio
async def test_external_download_enforces_streamed_size_limit_and_cleans_partial_file(monkeypatch, tmp_path):
    closed: list[bool] = []

    async def allow_test_url(url, *, allowed_hosts=None, **_kwargs):
        assert allowed_hosts == downloads_module.ALLOWED_MEDIA_HOSTS
        return urlsplit(url), "93.184.216.34"

    class FakeResponse:
        status_code = 200
        headers = {}

        async def aiter_bytes(self, _chunk_size):
            yield b"1234"
            yield b"5678"

        async def aclose(self):
            closed.append(True)

    class FakeClient:
        async def aclose(self):
            return None

        def build_request(self, method, url, headers=None):
            return httpx.Request(method, url, headers=headers or {})

        async def send(self, _request, *, stream):
            assert stream is True
            return FakeResponse()

    monkeypatch.setattr(downloads_module, "resolve_public_host", allow_test_url)
    monkeypatch.setattr(downloads_module, "_pinned_client", lambda *_args: FakeClient())
    target = tmp_path / "oversized.mp4"
    with pytest.raises(RuntimeError, match="大小限制"):
        await downloads_module._download_external_file("https://upos-sz.bilivideo.com/video.mp4", target, max_bytes=6)

    assert closed == [True]
    assert not target.exists()


def test_mixed_download_uses_safe_external_stream_helper(settings, store, ctx, monkeypatch):
    downloads = Downloads(settings, None, store, None)
    requested: list[dict[str, object]] = []
    raw_url = "https://upos-sz.bilivideo.com/progressive.mp4"

    async def fake_progressive(*_args):
        return {"rawUrl": raw_url, "quality": 80, "size": 2048}

    async def fake_download(url, destination, *, headers, max_redirects, on_progress):
        requested.append({"url": url, "headers": headers, "max_redirects": max_redirects})
        destination.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"v" * 2036)
        on_progress(2048)
        return 2048

    monkeypatch.setattr(downloads, "_fetch_progressive", fake_progressive)
    monkeypatch.setattr(downloads_module, "_download_external_file", fake_download)
    monkeypatch.setattr(downloads, "_valid_media_output", lambda *_args, **_kwargs: True)
    result = downloads._run_mixed(ctx, {}, "BV1xx411c7mD", 123, 80, "测试视频", 1, False)

    assert requested == [
        {
            "url": raw_url,
            "headers": {
                "Referer": "https://www.bilibili.com/",
                "User-Agent": settings.user_agent,
            },
            "max_redirects": settings.media_proxy_max_redirects,
        }
    ]
    assert result["transcoded"] is False
    assert Path(result["path"]).stat().st_size == 2048


@pytest.mark.asyncio
async def test_resumable_range_download_flushes_and_resumes(monkeypatch, tmp_path):
    payload = b"0123456789"
    server = FakeRangeServer(payload, fail_ranges={(4, 7), (8, 9)})

    async def allow_test_url(url, *, allowed_hosts=None, **_kwargs):
        assert allowed_hosts == downloads_module.ALLOWED_MEDIA_HOSTS
        return urlsplit(url), "93.184.216.34"

    monkeypatch.setattr(downloads_module, "resolve_public_host", allow_test_url)
    monkeypatch.setattr(downloads_module, "_pinned_client", lambda *_args: FakeRangeClient(server))
    part = tmp_path / "stream.part"
    with pytest.raises(RuntimeError, match="fake CDN failure"):
        await downloads_module._download_external_resumable(
            "https://upos-sz.bilivideo.com/video.mp4",
            part,
            stream_key="stable-stream",
            total_size=len(payload),
            chunk_size=4,
            max_concurrency=1,
            max_retries=0,
        )

    sidecar = downloads_module.sidecar_path(part)
    saved = downloads_module.load_metadata(sidecar, stream_key="stable-stream", total_size=len(payload), chunk_size=4)
    assert saved is not None
    assert 0 in saved.completed_chunks
    assert 1 not in saved.completed_chunks

    server.fail_ranges.clear()
    result = await downloads_module._download_external_resumable(
        "https://upos-sz.bilivideo.com/video.mp4?fresh=1",
        part,
        stream_key="stable-stream",
        total_size=len(payload),
        chunk_size=4,
        max_concurrency=1,
        max_retries=0,
    )
    assert result == len(payload)
    assert part.read_bytes() == payload
    assert server.requests.count((0, 3)) == 1
    assert server.requests.count((4, 7)) >= 2
    assert server.requests.count((8, 9)) == 2


@pytest.mark.asyncio
async def test_resumable_range_validates_early_eof_and_falls_back_when_unsupported(monkeypatch, tmp_path):
    payload = b"abcdefgh"

    async def allow_test_url(url, *, allowed_hosts=None, **_kwargs):
        assert allowed_hosts == downloads_module.ALLOWED_MEDIA_HOSTS
        return urlsplit(url), "93.184.216.34"

    monkeypatch.setattr(downloads_module, "resolve_public_host", allow_test_url)
    early_server = FakeRangeServer(payload, early_ranges={(0, 3)})
    monkeypatch.setattr(downloads_module, "_pinned_client", lambda *_args: FakeRangeClient(early_server))
    with pytest.raises(RuntimeError, match="提前结束"):
        await downloads_module._download_external_resumable(
            "https://upos-sz.bilivideo.com/video.mp4",
            tmp_path / "early.part",
            stream_key="early",
            total_size=len(payload),
            chunk_size=4,
            max_retries=0,
        )

    fallback_server = FakeRangeServer(payload, ignore_range=True)
    monkeypatch.setattr(downloads_module, "_pinned_client", lambda *_args: FakeRangeClient(fallback_server))
    part = tmp_path / "fallback.part"
    result = await downloads_module._download_external_resumable(
        "https://upos-sz.bilivideo.com/video.mp4",
        part,
        stream_key="fallback",
        total_size=len(payload),
        chunk_size=4,
        max_retries=0,
    )
    assert result == len(payload)
    assert part.read_bytes() == payload
    assert not downloads_module.sidecar_path(part).exists()
    assert fallback_server.requests == [None, None]


def test_mixed_download_tries_backup_url_after_primary_failure(settings, store, ctx, monkeypatch):
    downloads = Downloads(settings, None, store, None)
    requested: list[str] = []
    monkeypatch.setattr(downloads_module.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(downloads, "_valid_media_output", lambda *_args, **_kwargs: True)

    async def progressive(*_args):
        return {
            "rawUrl": "https://upos-sz.bilivideo.com/main.mp4",
            "rawBackupUrls": ["https://upos-sz-mirrorali.bilivideo.com/backup.mp4"],
            "quality": 80,
            "size": 2048,
        }

    async def download(url, destination, *, on_progress, **_kwargs):
        requested.append(url)
        if len(requested) == 1:
            raise RuntimeError("primary CDN failed")
        destination.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"v" * 2036)
        on_progress(2048)
        return 2048

    monkeypatch.setattr(downloads, "_fetch_progressive", progressive)
    monkeypatch.setattr(downloads_module, "_download_external_file", download)
    result = downloads._run_mixed(ctx, {}, "BV1", 123, 80, "backup", 1, False)

    assert result["transcoded"] is False
    assert Path(result["path"]).exists()
    assert requested == [
        "https://upos-sz.bilivideo.com/main.mp4",
        "https://upos-sz-mirrorali.bilivideo.com/backup.mp4",
    ]


def test_ffmpeg_download_refreshes_playurl_after_first_failure(settings, store, ctx, monkeypatch):
    calls: list[int] = []
    downloads = Downloads(settings, None, store, None)
    install_ffmpeg(monkeypatch)
    monkeypatch.setattr(downloads_module.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(downloads, "_valid_media_output", lambda *_args, **_kwargs: True)

    async def flaky_playurl(*_args):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("temporary playurl failure")
        return {"dash": False, "durl": [{"rawUrl": "https://upos-sz.bilivideo.com/v.mp4", "quality": 80}]}

    monkeypatch.setattr(downloads, "_fetch_playurl", flaky_playurl)
    result = downloads._run(ctx, {"bvid": "BV1", "cid": 1, "qn": 80, "type": "vonly", "title": "retry"})
    assert result["cached"] is False
    assert len(calls) == 2


def test_merged_download_accepts_multiplexed_durl(settings, store, ctx, monkeypatch):
    calls = install_ffmpeg(monkeypatch)
    downloads = Downloads(settings, None, store, None)
    play_calls: list[int] = []
    monkeypatch.setattr(downloads_module.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(downloads, "_valid_media_output", lambda *_args, **_kwargs: True)

    async def durl_playurl(*_args):
        play_calls.append(1)
        return {
            "dash": False,
            "duration": 10,
            "durl": [{"rawUrl": "https://upos-sz.bilivideo.com/mux.mp4", "quality": 80}],
        }

    monkeypatch.setattr(downloads, "_fetch_playurl", durl_playurl)
    result = downloads._run(ctx, {"bvid": "BV1", "cid": 1, "qn": 80, "type": "merged", "title": "mux"})

    command = calls[0]
    assert command.count("-i") == 1
    assert command[command.index("-map") + 1] == "0:v:0"
    assert "0:a:0?" in command
    assert result["cached"] is False
    assert len(play_calls) == 1


def test_durl_progress_uses_preview_stream_duration(settings, monkeypatch):
    store = FakeStore()
    ctx = JobContext("job", store, threading.Event())
    install_ffmpeg(monkeypatch, ["out_time_us=500000000", "progress=end"])
    downloads = Downloads(settings, None, store, None)

    async def preview_playurl(*_args):
        return {
            "dash": False,
            "duration": 4138,
            "durl": [
                {
                    "rawUrl": "https://upos-sz.bilivideo.com/preview.mp4",
                    "length": 1_000_300,
                    "quality": 16,
                }
            ],
        }

    monkeypatch.setattr(downloads, "_fetch_playurl", preview_playurl)
    monkeypatch.setattr(downloads, "_valid_media_output", lambda *_args, **_kwargs: True)
    downloads._run(ctx, {"bvid": "BV1", "cid": 1, "qn": 16, "type": "merged", "title": "preview"})

    progress_updates = [update for update in store.updates if "progress" in update and "message" in update]
    mid = next(update for update in progress_updates if "已下载 500s / 1000s" in update["message"])
    assert 0.5 < mid["progress"] < 0.6
    assert max(update["progress"] for update in store.updates if "progress" in update) == 0.99


def test_ffmpeg_download_rotates_dash_backup_url(settings, store, ctx, monkeypatch):
    calls: list[list[str]] = []
    downloads = Downloads(settings, None, store, None)
    monkeypatch.setattr(downloads, "_valid_media_output", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(downloads_module.time, "sleep", lambda _seconds: None)

    def fake_popen(command, **_kwargs):
        calls.append(list(command))
        code = 1 if len(calls) == 1 else 0
        if code == 0:
            Path(command[-1]).write_bytes(b"0" * 4096)
        return FakePopen(list(command), ["temporary CDN failure"], code)

    monkeypatch.setattr(downloads_module, "subprocess", FakeSubprocess(fake_popen))

    async def playurl(*_args):
        return {
            "dash": True,
            "duration": 10,
            "qualities": [
                {
                    "id": 80,
                    "rawUrl": "https://upos-sz.bilivideo.com/main.m4s",
                    "rawBackupUrls": ["https://upos-sz-mirrorali.bilivideo.com/backup.m4s"],
                }
            ],
            "audios": [],
        }

    monkeypatch.setattr(downloads, "_fetch_playurl", playurl)
    result = downloads._run(ctx, {"bvid": "BV1", "cid": 1, "qn": 80, "type": "vonly", "title": "backup"})

    assert result["cached"] is False
    inputs = [command[command.index("-i") + 1] for command in calls]
    assert inputs == [
        "https://upos-sz.bilivideo.com/main.m4s",
        "https://upos-sz-mirrorali.bilivideo.com/backup.m4s",
    ]


def test_ffmpeg_input_uses_supported_seekable_option():
    args = downloads_module._ffmpeg_input_args("https://cdn.example.com/video.m4s", "User-Agent: test\r\n")
    assert args[args.index("-seekable") + 1] == "0"
    assert "-http_seekable" not in args


def test_job_progress_never_moves_back_during_retry():
    store = FakeStore()
    ctx = JobContext("job", store, threading.Event())
    ctx.update(progress=0.18)
    ctx.update(stage="retry", progress=0.04)
    assert store.updates[-1]["progress"] == 0.18


def test_media_output_requires_requested_tracks_and_probe_duration(settings, store, tmp_path, monkeypatch):
    downloads = Downloads(settings, None, store, None)
    path = tmp_path / "sample.mp4"
    path.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"0" * 2036)
    monkeypatch.setattr(
        downloads_module.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout='{"streams":[{"codec_type":"video","duration":"3"}],"format":{"duration":"3"}}',
        ),
    )
    assert downloads._valid_media_output(path, require_video=True, require_audio=False)
    assert not downloads._valid_media_output(path, require_video=True, require_audio=True)


def test_media_output_rejects_missing_ffprobe(settings, store, tmp_path, monkeypatch):
    downloads = Downloads(settings, None, store, None)
    path = tmp_path / "sample.mp4"
    path.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"0" * 2036)

    def missing(*_args, **_kwargs):
        raise FileNotFoundError("ffprobe")

    monkeypatch.setattr(downloads_module.subprocess, "run", missing)
    assert not downloads._valid_media_output(path, require_video=True, require_audio=False)


def test_hls_without_cast_provider_reports_clear_error(settings, store, ctx):
    downloads = Downloads(settings, None, store, None)
    with pytest.raises(RuntimeError, match="投屏 HLS 下载不可用"):
        downloads._run_hls(ctx, {}, "BV1xx411c7mD", 1, 80, "标题", 1)


def test_hls_download_captures_hls_and_remuxes_to_mp4(settings, store, ctx, monkeypatch, tmp_path, offline):
    calls = install_ffmpeg(monkeypatch)
    workdir = tmp_path / "cast-dl" / "BV1xx411c7mD.1.80"
    cast = FakeCastService(workdir)
    downloads = Downloads(settings, None, store, None, cast_provider=lambda: cast)

    result = downloads._run_hls(ctx, {}, "BV1xx411c7mD", 1, 80, "测试视频", 1)

    assert cast.ensured == [("BV1xx411c7mD", 1, 80)]
    assert result["filename"].endswith("-hls-80.mp4")
    assert result["quality"] == 80
    assert result["qualityLabel"] == "1080P 高清"
    assert result["transcoded"] is False
    out = Path(result["path"])
    assert out.exists()
    assert out.stat().st_size == 4096

    cmd = calls[0]
    assert cmd[cmd.index("-i") + 1].endswith("download.m3u8")
    assert cmd[cmd.index("-c") + 1] == "copy"
    assert cmd[-1].endswith(".mp4")
    assert not workdir.exists()


def test_hls_download_uses_cast_channel_quality(settings, store, ctx, monkeypatch, tmp_path, offline):
    install_ffmpeg(monkeypatch)
    workdir = tmp_path / "cast-dl" / "BV1.1.120"
    cast = FakeCastService(workdir, qn=80, label="1080P 高清")
    downloads = Downloads(settings, None, store, None, cast_provider=lambda: cast)

    result = downloads._run_hls(ctx, {}, "BV1", 1, 120, "测试视频", 1)

    assert cast.ensured == [("BV1", 1, 120)]
    assert result["quality"] == 80
    assert result["filename"].endswith("-hls-80.mp4")


def test_hls_download_reuses_existing_file(settings, store, ctx, monkeypatch, tmp_path, offline):
    calls = install_ffmpeg(monkeypatch)
    workdir = tmp_path / "cast-dl" / "BV1.1.80"
    cast = FakeCastService(workdir)
    downloads = Downloads(settings, None, store, None, cast_provider=lambda: cast)
    target = Path(settings.download_dir) / "测试视频-BV1-hls-80.mp4"
    target.write_bytes(b"0" * 2048)

    result = downloads._run_hls(ctx, {}, "BV1", 1, 80, "测试视频", 1)

    assert result["cached"] is True
    assert calls == []
    assert not workdir.exists()


def test_hls_download_reports_mux_failure(settings, store, ctx, monkeypatch, tmp_path, offline):
    install_ffmpeg(monkeypatch)
    workdir = tmp_path / "cast-dl" / "BV1.1.80"
    cast = FakeCastService(workdir, code=1)
    downloads = Downloads(settings, None, store, None, cast_provider=lambda: cast)

    with pytest.raises(RuntimeError, match="投屏封装失败"):
        downloads._run_hls(ctx, {}, "BV1", 1, 80, "测试视频", 1)
    assert not workdir.exists()


def test_hls_download_reports_remux_failure(settings, store, ctx, monkeypatch, tmp_path, offline):
    install_ffmpeg(monkeypatch, lines=["Conversion failed"], code=1)
    workdir = tmp_path / "cast-dl" / "BV1.1.80"
    cast = FakeCastService(workdir)
    downloads = Downloads(settings, None, store, None, cast_provider=lambda: cast)

    with pytest.raises(RuntimeError, match="m3u8 转存失败"):
        downloads._run_hls(ctx, {}, "BV1", 1, 80, "测试视频", 1)
    assert not workdir.exists()


def test_hls_cancel_raises_job_cancelled(settings, store, ctx, monkeypatch, tmp_path, offline):
    install_ffmpeg(monkeypatch, lines=["out_time_us=1"])
    workdir = tmp_path / "cast-dl" / "BV1.1.80"
    cast = FakeCastService(workdir)
    ctx.cancelled.set()
    downloads = Downloads(settings, None, store, None, cast_provider=lambda: cast)

    with pytest.raises(JobCancelled):
        downloads._run_hls(ctx, {}, "BV1", 1, 80, "测试视频", 1)
    assert not workdir.exists()


def test_remux_cancel_cleans_temporary_output(settings, ctx, monkeypatch, tmp_path):
    downloads = Downloads(settings, None, FakeStore(), None)
    playlist = tmp_path / "download.m3u8"
    playlist.write_text("#EXTM3U\n", encoding="utf-8")
    out = tmp_path / "out.mp4"

    class Proc:
        def __init__(self):
            self.returncode = None
            self.stdout = self._lines()

        def _lines(self):
            ctx.cancelled.set()
            yield "out_time_us=1"

        def kill(self):
            self.returncode = -9

        def wait(self, timeout=None):
            self.returncode = self.returncode if self.returncode is not None else 0
            return self.returncode

    proc = Proc()
    monkeypatch.setattr(downloads_module.subprocess, "Popen", lambda *_args, **_kwargs: proc)
    with pytest.raises(JobCancelled):
        downloads._remux(ctx, playlist, out, 10)
    assert not out.exists()
    assert not list(Path(settings.tmp_dir).glob("dl-*.mp4"))


def test_hls_download_retries_after_cast_failure(settings, store, ctx, monkeypatch, tmp_path, offline):
    install_ffmpeg(monkeypatch)
    workdir = tmp_path / "cast-dl" / "BV1.1.80"
    attempts = {"count": 0}

    class FlakyCast(FakeCastService):
        async def ensure(self, bvid, cid, qn, **kwargs):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise RuntimeError("temporary CDN failure")
            return await super().ensure(bvid, cid, qn, **kwargs)

    cast = FlakyCast(workdir)
    downloads = Downloads(settings, None, store, None, cast_provider=lambda: cast)
    result = downloads._run_hls(ctx, {}, "BV1", 1, 80, "测试视频", 1)
    assert result["cached"] is False
    assert attempts["count"] == 2


def test_local_playlist_normalises_segment_paths(settings, store, tmp_path):
    downloads = Downloads(settings, None, store, None)
    playlist = tmp_path / "index.m3u8"
    playlist.write_text(
        "#EXTM3U\n#EXTINF:4.0,\n/tmp/cast/BV1/seg00000.ts\n#EXTINF:4.0,\nseg00001.ts\n#EXT-X-ENDLIST\n",
        encoding="utf-8",
    )

    local = downloads._local_playlist(playlist)

    body = local.read_text(encoding="utf-8")
    assert local.name == "download.m3u8"
    assert "/tmp/cast" not in body
    assert "seg00000.ts" in body
    assert "seg00001.ts" in body
    assert "#EXT-X-ENDLIST" in body


def test_cast_isolated_service_uses_own_root(settings):
    from app.cast import CastService

    service = CastService(settings, None)
    other = service.isolated()

    assert other is not service
    assert other.settings is service.settings
    assert other._root_dir != service._root_dir


async def test_download_job_accepts_hls_type(api, app, monkeypatch):
    started: list[dict] = []

    def fake_start(payload):
        started.append(payload)
        return {
            "id": "job1",
            "kind": "download",
            "status": "queued",
            "payload": payload,
            "progress": 0.0,
        }

    monkeypatch.setattr(app.state.downloads, "start", fake_start)
    res = await api.post("/api/download/jobs", json={"bvid": "BV1", "cid": 1, "qn": 80, "type": "hls"})

    assert res.status_code == 200, res.text
    assert started[0]["type"] == "hls"


async def test_download_batch_accepts_hls_type(api, app, monkeypatch):
    started: list[dict] = []

    def fake_start(payload):
        started.append(payload)
        return {
            "id": f"job{len(started)}",
            "kind": "download",
            "status": "queued",
            "payload": payload,
            "progress": 0.0,
        }

    monkeypatch.setattr(app.state.downloads, "start", fake_start)
    res = await api.post(
        "/api/download/batch",
        json={"items": [{"bvid": "BV1", "cid": 1}], "type": "hls", "qn": 80},
    )

    assert res.status_code == 200, res.text
    assert res.json()["count"] == 1
    assert started[0]["type"] == "hls"


async def test_bad_type_message_mentions_hls(api):
    res = await api.post("/api/download/jobs", json={"bvid": "BV1", "type": "nope"})

    assert res.status_code == 400
    assert "hls" in res.text
