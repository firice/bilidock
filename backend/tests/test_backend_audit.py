from __future__ import annotations

import asyncio
import io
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
from app.routers import bili_api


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


def _dash_rotation_payload() -> dict:
    return {
        "dash": True,
        "duration": 120,
        "qualities": [
            {
                "id": 80,
                "codecs": "avc1.640032",
                "width": 1920,
                "height": 1080,
                "bandwidth": 1900,
                "url": "https://cdn.example/video-primary.m4s",
                "backupUrls": [
                    "https://cdn.example/video-backup-1.m4s",
                    "https://cdn.example/video-backup-2.m4s",
                ],
                "initRange": "0-800",
                "indexRange": "801-2000",
            }
        ],
        "audios": [
            {
                "id": 30280,
                "bandwidth": 320,
                "codecs": "mp4a.40.2",
                "url": "https://cdn.example/audio-primary.m4s",
                "backupUrls": ["https://cdn.example/audio-backup-1.m4s"],
                "initRange": "0-700",
                "indexRange": "701-1500",
            }
        ],
    }


async def test_mpd_and_stream_keep_video_audio_backup_candidates_independent(api, monkeypatch):
    async def fake_get_playurl(*args, **kwargs) -> dict:
        return _dash_rotation_payload()

    monkeypatch.setattr(bili_api.video_service, "get_playurl", fake_get_playurl)

    response = await api.get(
        "/api/video/BV1xx411c7mD/mpd",
        params={"cid": 1, "qn": 80, "audio": 30280},
    )
    assert response.status_code == 200
    body = response.text
    assert "video-primary.m4s" in body
    assert "video-backup-1.m4s" in body
    assert "video-backup-2.m4s" in body
    assert "audio-primary.m4s" in body
    assert "audio-backup-1.m4s" in body

    rotated = await api.get(
        "/api/video/BV1xx411c7mD/mpd",
        params={
            "cid": 1,
            "qn": 80,
            "audio": 30280,
            "video_index": 1,
            "audio_index": 0,
        },
    )
    assert rotated.status_code == 200
    rotated_body = rotated.text
    assert "video-backup-1.m4s" in rotated_body
    assert "video-primary.m4s" not in rotated_body
    assert "audio-primary.m4s" in rotated_body
    assert "audio-backup-1.m4s" not in rotated_body

    audio = await api.get(
        "/api/video/BV1xx411c7mD/stream",
        params={"cid": 1, "type": "audio", "audioQn": 30280, "audio_index": 1},
    )
    assert audio.status_code == 302
    assert audio.headers["location"] == "https://cdn.example/audio-backup-1.m4s"

    async def fake_durl_playurl(*args, **kwargs):
        return {
            "dash": False,
            "durl": [
                {},
                {"url": "https://cdn.example/muxed.mp4", "backupUrls": ["https://cdn.example/muxed-backup.mp4"]},
            ],
        }

    monkeypatch.setattr(bili_api.video_service, "get_playurl", fake_durl_playurl)
    muxed = await api.get(
        "/api/video/BV1xx411c7mD/stream",
        params={"cid": 1, "type": "video", "video_index": 1},
    )
    assert muxed.status_code == 302
    assert muxed.headers["location"] == "https://cdn.example/muxed-backup.mp4"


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


async def test_cast_stderr_drains_to_bounded_tail(settings, monkeypatch, tmp_path):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    payload = b"prefix\n" + (b"x" * (cast_mod.STDERR_TAIL_BYTES + 128)) + b"final tail\n"

    async def fake_playurl(bvid: str, cid: int, **kwargs) -> dict:
        return _dash_payload()

    class Proc:
        def __init__(self):
            self.returncode = None
            self.stderr = io.BytesIO(payload)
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

    proc = Proc()
    captured = {}

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return proc

    service._playurl = fake_playurl
    monkeypatch.setattr(cast_mod.subprocess, "Popen", fake_popen)

    session = await service.ensure("BV1xx411c7mD", 4, 80)
    thread = session["stderrThread"]
    assert thread is not None
    thread.join(1)
    assert captured["kwargs"]["stderr"] is cast_mod.subprocess.PIPE
    assert len(session["stderrTail"]) <= cast_mod.STDERR_TAIL_BYTES
    assert bytes(session["stderrTail"]).endswith(b"final tail\n")
    service.close_all()


async def test_cast_spawn_maps_durl_only_to_single_input_hls(settings, monkeypatch, tmp_path):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    captured = {}

    async def fake_playurl(bvid: str, cid: int, **kwargs) -> dict:
        return {
            "dash": False,
            "duration": 4138,
            "durl": [{"rawUrl": "https://cdn.example/video.mp4", "quality": 80, "length": 2000}],
        }

    class Proc(FakeProc):
        def __init__(self):
            super().__init__()
            self.stderr = io.BytesIO()

    proc = Proc()

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        return proc

    service._playurl = fake_playurl
    monkeypatch.setattr(cast_mod.subprocess, "Popen", fake_popen)
    session = await service.ensure("BV1xx411c7mD", 8, 80)

    cmd = captured["cmd"]
    assert cmd.count("-i") == 1
    assert "https://cdn.example/video.mp4" in cmd
    assert "0:v:0" in cmd
    assert "0:a:0?" in cmd
    assert "1:a:0" not in cmd
    assert session["qn"] == 80
    assert session["duration"] == 2
    service.close_all()


async def test_cast_durl_skips_empty_first_item(settings, monkeypatch, tmp_path):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    captured = {}

    async def fake_playurl(bvid: str, cid: int, **kwargs) -> dict:
        return {
            "dash": False,
            "durl": [
                {},
                {"url": "https://cdn.example/video.mp4", "quality": 80},
            ],
        }

    class Proc(FakeProc):
        def __init__(self):
            super().__init__()
            self.stderr = io.BytesIO()

    service._playurl = fake_playurl

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        return Proc()

    monkeypatch.setattr(cast_mod.subprocess, "Popen", fake_popen)
    await service.ensure("BV1xx411c7mD", 10, 80)
    assert "https://cdn.example/video.mp4" in captured["cmd"]
    service.close_all()


async def test_cast_wait_playlist_rotates_durl_backup(settings, monkeypatch, tmp_path):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    commands: list[list[str]] = []

    async def fake_playurl(bvid: str, cid: int, **kwargs) -> dict:
        return {
            "dash": False,
            "durl": [
                {
                    "url": "https://cdn.example/primary.mp4",
                    "backup_url": ["https://cdn.example/backup.mp4"],
                    "quality": 80,
                    "length": 4000,
                }
            ],
        }

    service._playurl = fake_playurl

    def fake_popen(cmd, **kwargs):
        commands.append(list(cmd))
        proc = FakeProc(1 if len(commands) == 1 else 0)
        if len(commands) == 2:
            playlist = Path(cmd[-1])
            playlist.parent.mkdir(parents=True, exist_ok=True)
            playlist.write_text("#EXTM3U\n#EXTINF:4,\nseg00000.ts\n", encoding="utf-8")
            segment = Path(cmd[cmd.index("-hls_segment_filename") + 1].replace("%05d", "00000"))
            segment.write_bytes(b"segment")
        return proc

    monkeypatch.setattr(cast_mod.subprocess, "Popen", fake_popen)
    key = "BV1xx411c7mD.11.80"
    await service.ensure("BV1xx411c7mD", 11, 80)
    playlist = await service.wait_playlist(key, timeout=2)
    assert len(commands) == 2
    assert "https://cdn.example/backup.mp4" in commands[1]
    assert playlist.exists()
    service.close_all()


async def test_cast_wait_playlist_failure_cleans_session_and_keeps_stderr_tail(settings, monkeypatch, tmp_path):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    error_tail = b"decoder failed: bad input\n"

    class Proc:
        def __init__(self):
            self.returncode = 1
            self.stderr = io.BytesIO(error_tail)
            self.waited = False

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            self.waited = True
            return self.returncode

    async def fake_playurl(bvid: str, cid: int, **kwargs) -> dict:
        return _dash_payload()

    proc = Proc()
    service._playurl = fake_playurl
    monkeypatch.setattr(cast_mod.subprocess, "Popen", lambda *args, **kwargs: proc)

    key = "BV1xx411c7mD.5.80"
    await service.ensure("BV1xx411c7mD", 5, 80)
    with pytest.raises(cast_mod.CastError, match="decoder failed: bad input"):
        await service.wait_playlist(key, timeout=1)

    assert key not in service._sessions
    assert proc.waited is True
    assert proc.stderr.closed is True
    assert not (tmp_path / "cast" / key).exists()


async def test_cast_wait_playlist_timeout_drops_only_current_session(settings, tmp_path):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    key = "BV1xx411c7mD.6.80"
    workdir = Path(service._root) / key
    workdir.mkdir(parents=True)

    proc = FakeProc()
    proc.returncode = None
    service._sessions[key] = {
        "key": key,
        "dir": workdir,
        "proc": proc,
        "qn": 80,
        "label": "1080P 高清",
        "codec": "avc1",
        "duration": 10,
        "createdAt": time.time(),
        "usedAt": time.time(),
    }

    with pytest.raises(cast_mod.CastError, match="封装超时"):
        await service.wait_playlist(key, timeout=0)

    assert key not in service._sessions
    assert proc.killed is True
    assert not workdir.exists()


async def test_cast_wait_playlist_cancel_drops_session(settings, tmp_path, monkeypatch):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    key = "BV1xx411c7mD.9.80"
    workdir = Path(service._root) / key
    workdir.mkdir(parents=True)
    proc = FakeProc()
    proc.returncode = None
    service._sessions[key] = {
        "key": key,
        "dir": workdir,
        "proc": proc,
        "qn": 80,
        "label": "1080P 高清",
        "codec": "avc1",
        "duration": 10,
        "createdAt": time.time(),
        "usedAt": time.time(),
    }

    async def cancel_sleep(_seconds):
        raise asyncio.CancelledError()

    monkeypatch.setattr(cast_mod.asyncio, "sleep", cancel_sleep)
    with pytest.raises(asyncio.CancelledError):
        await service.wait_playlist(key, timeout=5)
    assert key not in service._sessions
    assert proc.killed is True
    assert not workdir.exists()


async def test_cast_wait_playlist_does_not_drop_replacement_session(settings, tmp_path):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    key = "BV1xx411c7mD.7.80"
    old_dir = Path(service._root) / key
    old_dir.mkdir(parents=True)
    new_dir = Path(service._root) / (key + "-new")
    new_dir.mkdir(parents=True)

    replacement = {
        "key": key,
        "dir": new_dir,
        "proc": FakeProc(0),
        "qn": 80,
        "label": "1080P 高清",
        "codec": "avc1",
        "duration": 10,
        "createdAt": time.time(),
        "usedAt": time.time(),
    }

    class SwappingProc(FakeProc):
        def __init__(self):
            super().__init__(1)
            self.swapped = False

        def poll(self):
            if not self.swapped:
                self.swapped = True
                service._sessions[key] = replacement
            return self.returncode

    old_proc = SwappingProc()
    service._sessions[key] = {
        "key": key,
        "dir": old_dir,
        "proc": old_proc,
        "qn": 80,
        "label": "1080P 高清",
        "codec": "avc1",
        "duration": 10,
        "createdAt": time.time(),
        "usedAt": time.time(),
    }

    with pytest.raises(cast_mod.CastError, match="封装失败"):
        await service.wait_playlist(key, timeout=1)

    assert service._sessions[key] is replacement
    assert old_proc.killed is False
    service.close_all()
    assert not new_dir.exists()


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


def test_cancel_race_does_not_mark_done_after_cancel(store):
    manager = JobManager(store, max_workers=1)
    started = threading.Event()
    gate = threading.Event()

    def runner(_ctx, _payload):
        started.set()
        gate.wait(2)
        return {"ok": True}

    job = manager.submit("download", {}, runner)
    assert started.wait(2)
    assert manager.cancel(job["id"]) is True
    gate.set()
    deadline = time.time() + 2
    while time.time() < deadline:
        current = store.get_job(job["id"])
        if current and current["status"] in ("done", "cancelled"):
            break
        time.sleep(0.01)
    assert store.get_job(job["id"])["status"] == "cancelled"
    manager.shutdown()
