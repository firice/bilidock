from __future__ import annotations

import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app import cast as cast_mod
from app.asr import fastdl, ghnet
from app.downloads import Downloads, safe_filename
from app.jobs import JobManager


class _Resp:
    def __init__(self, body: bytes, status: int = 206, headers: dict | None = None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body

    def iter_bytes(self, size: int = 0):
        yield self._body

    def close(self) -> None:
        return None


def _install_client(monkeypatch, handler) -> None:
    class _ResponseCtx:
        def __init__(self, response):
            self._response = response

        def __enter__(self):
            return self._response

        def __exit__(self, *exc):
            return False

        def __getattr__(self, name):
            return getattr(self._response, name)

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def build_request(self, method, url, headers=None, **kwargs):
            return httpx.Request(method, url, headers=headers or {})

        def send(self, request, stream=False):
            return _ResponseCtx(handler(request))

    monkeypatch.setattr(fastdl, "_client", lambda *args, **kwargs: _FakeClient())


def _range_body(payload: bytes, request: httpx.Request) -> bytes:
    rng = request.headers.get("Range", "")
    if not rng.startswith("bytes="):
        return payload
    spec = rng.split("=", 1)[1]
    start_text, _, end_text = spec.partition("-")
    start = int(start_text or 0)
    end = int(end_text) if end_text else len(payload) - 1
    return payload[start : end + 1]


def test_download_parallel_retries_failed_segment_on_another_lane(tmp_path: Path, monkeypatch):
    payload = b"0123456789" * 100
    tried: list[str] = []

    def handler(request: httpx.Request):
        host = request.url.host
        tried.append(host)
        if host == "bad.example":
            raise httpx.ConnectError("reset", request=request)
        body = _range_body(payload, request)
        return _Resp(
            body,
            headers={
                "content-length": str(len(body)),
                "content-range": f"bytes {request.headers.get('Range', '').split('=', 1)[1]}/{len(payload)}",
            },
        )

    channels = [
        fastdl.Channel(name="bad", url="https://bad.example/x"),
        fastdl.Channel(name="good", url="https://good.example/x"),
    ]
    monkeypatch.setattr(fastdl, "channels_for", lambda url, prefixes=(): channels)
    monkeypatch.setattr(fastdl, "rank_channels", lambda chans, timeout=0: [(ch, 100.0) for ch in chans])
    monkeypatch.setattr(time, "sleep", lambda *args: None)
    _install_client(monkeypatch, handler)

    dest = tmp_path / "model.bin"
    report = fastdl.download_parallel("https://github.com/x", dest, threads=1, lanes=2)

    assert dest.read_bytes() == payload
    assert "bad.example" in tried
    assert "good.example" in tried
    assert report.segments == 2


def test_download_parallel_single_stream_reports_elapsed_time(tmp_path: Path, monkeypatch):
    payload = b"model-bytes" * 100

    def handler(request: httpx.Request):
        if request.headers.get("Range") == "bytes=0-0":
            return _Resp(b"", status=200, headers={})
        return _Resp(payload, status=200, headers={"content-length": str(len(payload))})

    monkeypatch.setattr(fastdl, "channels_for", lambda url, prefixes=(): [fastdl.Channel(name="only", url=url)])
    monkeypatch.setattr(fastdl, "rank_channels", lambda chans, timeout=0: [(ch, 1.0) for ch in chans])
    _install_client(monkeypatch, handler)

    dest = tmp_path / "model.bin"
    report = fastdl.download_parallel("https://github.com/x", dest, threads=2, lanes=1)

    assert dest.read_bytes() == payload
    assert report.seconds > 0
    assert report.speed_mb > 0


def test_download_parallel_removes_partial_output_when_verify_fails(tmp_path: Path, monkeypatch):
    payload = b"hello" * 100

    def handler(request: httpx.Request):
        body = _range_body(payload, request)
        return _Resp(
            body,
            headers={
                "content-length": str(len(body)),
                "content-range": f"bytes {request.headers.get('Range', '').split('=', 1)[1]}/{len(payload)}",
            },
        )

    monkeypatch.setattr(fastdl, "channels_for", lambda url, prefixes=(): [fastdl.Channel(name="a", url="https://a/x")])
    monkeypatch.setattr(fastdl, "rank_channels", lambda chans, timeout=0: [(ch, 100.0) for ch in chans])
    _install_client(monkeypatch, handler)

    dest = tmp_path / "model.bin"
    with pytest.raises(RuntimeError, match="sha256"):
        fastdl.download_parallel("https://github.com/x", dest, expected_sha256="00" * 32)

    assert not dest.exists()
    assert not dest.with_name(dest.name + ".parts").exists()


def test_github_ip_transport_preserves_request_body(monkeypatch):
    captured: list[httpx.Request] = []

    transport = ghnet.GitHubIPTransport(hosts=("github.com",))
    monkeypatch.setattr(ghnet, "resolve_host_ips", lambda host, **kwargs: ["9.9.9.9"])

    def fake_handle(self, request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake_handle)

    request = httpx.Request("POST", "https://github.com/k2-fsa/x", content=b"payload-bytes")
    transport.handle_request(request)

    assert captured[0].content == b"payload-bytes"
    assert captured[0].url.host == "9.9.9.9"


def test_github_ip_transport_does_not_mutate_original_headers(monkeypatch):
    transport = ghnet.GitHubIPTransport(hosts=("github.com",))
    monkeypatch.setattr(ghnet, "resolve_host_ips", lambda host, **kwargs: ["9.9.9.9"])

    def fake_handle(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake_handle)

    request = httpx.Request("GET", "https://github.com/k2-fsa/x", headers={"Host": "cdn.example.com"})
    transport.handle_request(request)

    assert request.headers["Host"] == "cdn.example.com"


class FakeProc:
    def __init__(self, code: int = 0) -> None:
        self.returncode = code
        self.stderr = None
        self.killed = False

    def poll(self) -> int:
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None) -> int:
        return self.returncode


def _dash_payload() -> dict:
    return {
        "dash": {
            "video": [
                {
                    "id": 80,
                    "codecs": "avc1.640032",
                    "width": 1920,
                    "height": 1080,
                    "bandwidth": 1900,
                    "baseUrl": "https://cdn.example.com/v80.m4s",
                }
            ],
            "audio": [{"id": 30280, "baseUrl": "https://cdn.example.com/a80.m4s"}],
        }
    }


async def test_cast_spawn_reports_missing_ffmpeg_and_cleans_workdir(settings, monkeypatch, tmp_path):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    service.settings = settings.model_copy(update={"ffmpeg_bin": "/nonexistent/ffmpeg"})

    async def fake_playurl(bvid: str, cid: int, **kwargs) -> dict:
        return _dash_payload()

    service._playurl = fake_playurl

    def boom(*args, **kwargs):
        raise OSError("No such file or directory")

    monkeypatch.setattr(cast_mod.subprocess, "Popen", boom)

    with pytest.raises(cast_mod.CastError, match="ffmpeg"):
        await service.ensure("BV1xx411c7mD", 1, 80)

    assert not (tmp_path / "cast" / "BV1xx411c7mD.1.80").exists()


async def test_cast_segment_served_after_ffmpeg_finished(api, app):
    service = app.state.cast
    key = "BV1xx411c7mD.1.80"
    workdir = Path(service._root) / key
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "seg00000.ts").write_bytes(b"0" * 32)
    service._sessions[key] = {
        "key": key,
        "dir": workdir,
        "proc": FakeProc(0),
        "qn": 80,
        "label": "1080P 高清",
        "codec": "avc1",
        "duration": 10,
        "createdAt": time.time(),
        "usedAt": time.time(),
    }

    sig = cast_mod.signed_key(app.state.settings.secret_key, "BV1xx411c7mD", 1, 80)
    resp = await api.get(f"/api/cast/{key}/seg00000.ts?sig={sig}")

    assert resp.status_code == 200, resp.text
    assert resp.content == b"0" * 32


async def test_cast_playlist_served_after_ffmpeg_finished(api, app):
    service = app.state.cast
    key = "BV1xx411c7mD.2.80"
    workdir = Path(service._root) / key
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "index.m3u8").write_text("#EXTM3U\n#EXTINF:4.0,\nseg00000.ts\n", encoding="utf-8")
    (workdir / "seg00000.ts").write_bytes(b"0" * 32)
    service._sessions[key] = {
        "key": key,
        "dir": workdir,
        "proc": FakeProc(0),
        "qn": 80,
        "label": "1080P 高清",
        "codec": "avc1",
        "duration": 10,
        "createdAt": time.time(),
        "usedAt": time.time(),
    }

    sig = cast_mod.signed_key(app.state.settings.secret_key, "BV1xx411c7mD", 2, 80)
    resp = await api.get(f"/api/cast/{key}/index.m3u8?sig={sig}")

    assert resp.status_code == 200, resp.text
    assert "seg00000.ts" in resp.text


def test_download_text_output_stays_inside_download_dir(settings, store, monkeypatch):
    downloads = Downloads(settings, None, store, None)
    ctx = SimpleNamespace(
        job_id="job-1",
        store=store,
        update=lambda **kwargs: None,
        check=lambda: None,
        cancelled=threading.Event(),
    )

    async def fake_danmaku(cid: int):
        return [{"t": 1.0, "text": "hello"}]

    monkeypatch.setattr(downloads, "_fetch_danmaku", fake_danmaku)

    result = downloads._run_text(ctx, {"bvid": "../../evil", "cid": 1}, "danmaku")
    out = Path(result["path"])
    root = Path(settings.download_dir).resolve()

    assert out.resolve().parent == root
    assert out.exists()
    assert not (root.parent / "evil-danmaku.ass").exists()


def test_download_target_path_rejects_traversal(settings, store):
    downloads = Downloads(settings, None, store, None)

    with pytest.raises(RuntimeError, match="文件名非法"):
        downloads._target_path("../escaped.mp4")


def test_hls_session_cleanup_reaps_process_and_closes_stderr(settings, store, tmp_path):
    downloads = Downloads(settings, None, store, None)
    workdir = tmp_path / "capture"
    workdir.mkdir()
    (workdir / "seg00000.ts").write_bytes(b"segment")

    class Stderr:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    class Proc:
        def __init__(self, stderr):
            self.returncode = None
            self.stderr = stderr
            self.killed = False
            self.waited = False

        def poll(self):
            return self.returncode

        def kill(self):
            self.killed = True
            self.returncode = -9

        def wait(self, timeout=None):
            self.waited = True
            return self.returncode

    stderr = Stderr()
    proc = Proc(stderr)
    downloads._drop_session({"dir": workdir, "proc": proc})

    assert proc.killed is True
    assert proc.waited is True
    assert stderr.closed is True
    assert not workdir.exists()


async def test_cast_playlist_respawns_after_failed_capture(api, app, monkeypatch):
    service = app.state.cast
    key = "BV1xx411c7mD.3.80"
    workdir = Path(service._root) / key
    workdir.mkdir(parents=True, exist_ok=True)
    service._sessions[key] = {
        "key": key,
        "dir": workdir,
        "proc": FakeProc(0),
        "qn": 80,
        "label": "1080P 高清",
        "codec": "avc1",
        "duration": 10,
        "createdAt": time.time(),
        "usedAt": time.time(),
    }
    calls: list[tuple[str, int, int]] = []

    async def fake_ensure(bvid: str, cid: int, qn: int) -> dict:
        calls.append((bvid, cid, qn))
        (workdir / "index.m3u8").write_text("#EXTM3U\n#EXTINF:4.0,\nseg00000.ts\n", encoding="utf-8")
        (workdir / "seg00000.ts").write_bytes(b"0" * 32)
        return service._sessions[key]

    monkeypatch.setattr(service, "ensure", fake_ensure)

    sig = cast_mod.signed_key(app.state.settings.secret_key, "BV1xx411c7mD", 3, 80)
    resp = await api.get(f"/api/cast/{key}/index.m3u8?sig={sig}")

    assert resp.status_code == 200, resp.text
    assert calls == [("BV1xx411c7mD", 3, 80)]


def test_download_filename_fits_filesystem_byte_limit(settings, store):
    downloads = Downloads(settings, None, store, None)

    name = downloads._target_path(f"{safe_filename('中' * 80)}-BV1xx411c7mD-video-120.mp4").name

    assert len(name.encode("utf-8")) <= 255
    assert name.endswith(".mp4")


def test_download_text_output_with_long_chinese_title(settings, store, monkeypatch):
    downloads = Downloads(settings, None, store, None)
    ctx = SimpleNamespace(
        job_id="job-1",
        store=store,
        update=lambda **kwargs: None,
        check=lambda: None,
        cancelled=threading.Event(),
    )

    async def fake_danmaku(cid: int):
        return [{"t": 1.0, "text": "hello"}]

    monkeypatch.setattr(downloads, "_fetch_danmaku", fake_danmaku)

    result = downloads._run_text(ctx, {"bvid": "BV1xx411c7mD", "cid": 1, "title": "中" * 80}, "danmaku")
    out = Path(result["path"])

    assert out.exists()
    assert len(out.name.encode("utf-8")) <= 255
    assert out.resolve().parent == Path(settings.download_dir).resolve()


class _FakeCast:
    def __init__(self, workdir: Path):
        self.workdir = workdir
        self.ensured: list[tuple[str, int, int]] = []

    def isolated(self, client=None, tag: str = "") -> _FakeCast:
        return self

    async def ensure(self, bvid: str, cid: int, qn: int) -> dict:
        self.ensured.append((bvid, cid, qn))
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "index.m3u8").write_text("#EXTM3U\n#EXTINF:4.0,\nseg00000.ts\n", encoding="utf-8")
        (self.workdir / "seg00000.ts").write_bytes(b"0" * 32)
        return {
            "key": f"{bvid}.{cid}.{qn}",
            "dir": self.workdir,
            "proc": FakeProc(0),
            "qn": qn,
            "label": "1080P 高清",
            "duration": 10,
        }


def test_hls_download_skips_capture_when_file_already_exists(settings, store, monkeypatch, tmp_path):
    @asynccontextmanager
    async def fake_session(_settings, _store):
        yield object()

    monkeypatch.setattr("app.bili.session.bili_session", fake_session)

    ctx = SimpleNamespace(
        job_id="job-1",
        store=store,
        update=lambda **kwargs: None,
        check=lambda: None,
        cancelled=threading.Event(),
    )
    workdir = tmp_path / "cast-dl"
    cast = _FakeCast(workdir)
    downloads = Downloads(settings, None, store, None, cast_provider=lambda: cast)
    monkeypatch.setattr(downloads, "_valid_media_output", lambda *_args, **_kwargs: True)
    target = Path(settings.download_dir) / "标题-BV1xx411c7mD-hls-80.mp4"
    target.write_bytes(b"\x00\x00\x00\x20ftypisom" + b"0" * 2036)

    result = downloads._run_hls(ctx, {}, "BV1xx411c7mD", 1, 80, "标题", 1)

    assert result["cached"] is True
    assert result["quality"] == 80
    assert cast.ensured == []
    assert not workdir.exists()


def test_cancelled_queued_job_never_runs(store):
    manager = JobManager(store, max_workers=1)
    release = threading.Event()
    running = threading.Event()

    def blocker(ctx, payload):
        running.set()
        release.wait(5)
        return {}

    def runner(ctx, payload):
        raise AssertionError("cancelled job must not run")

    manager.submit("test", {}, blocker)
    assert running.wait(5)
    job = manager.submit("test", {}, runner)

    assert manager.cancel(job["id"]) is True
    release.set()
    deadline = time.time() + 5
    final = None
    while time.time() < deadline:
        final = store.get_job(job["id"])
        if final and final["status"] in ("cancelled", "error", "done"):
            break
        time.sleep(0.05)

    assert final is not None
    assert final["status"] == "cancelled"
    manager.shutdown()
