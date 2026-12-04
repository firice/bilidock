from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import downloads as downloads_module
from app.downloads import Downloads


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
