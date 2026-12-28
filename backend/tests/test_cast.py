from __future__ import annotations

import time
from pathlib import Path

import pytest

from app import cast as cast_mod


def _dash_payload():
    return {
        "dash": {
            "video": [
                {
                    "id": 80,
                    "codecs": "hev1.1.6.L150.90",
                    "width": 1920,
                    "height": 1080,
                    "bandwidth": 2000,
                    "baseUrl": "https://cdn.example.com/v80-hevc.m4s",
                },
                {
                    "id": 80,
                    "codecs": "avc1.640032",
                    "width": 1920,
                    "height": 1080,
                    "bandwidth": 1900,
                    "baseUrl": "https://cdn.example.com/v80-avc.m4s",
                },
                {
                    "id": 64,
                    "codecs": "avc1.640028",
                    "width": 1280,
                    "height": 720,
                    "bandwidth": 1000,
                    "baseUrl": "https://cdn.example.com/v64.m4s",
                },
                {
                    "id": 16,
                    "codecs": "avc1.64001E",
                    "width": 640,
                    "height": 360,
                    "bandwidth": 300,
                    "baseUrl": "https://cdn.example.com/v16.m4s",
                },
            ],
            "audio": [{"id": 30280, "baseUrl": "https://cdn.example.com/a80.m4s"}],
        },
        "support_formats": [
            {"quality": 80, "new_description": "1080P 高清"},
            {"quality": 64, "new_description": "720P 准高清"},
            {"quality": 16, "new_description": "360P 流畅"},
        ],
    }


def test_build_qualities_sorted_and_labelled():
    qualities = cast_mod.build_qualities(_dash_payload()["dash"], _dash_payload()["support_formats"])
    assert [q["qn"] for q in qualities] == [80, 64, 16]
    assert qualities[0]["label"] == "1080P 高清"
    assert qualities[0]["height"] == 1080

    assert qualities[0]["codec"].startswith("avc1")
    assert qualities[0]["hevOnly"] is False


def test_build_qualities_uses_known_label_or_height():
    dash = {"video": [{"id": 32, "codecs": "avc1", "height": 480, "baseUrl": "https://cdn/x.m4s"}]}
    qualities = cast_mod.build_qualities(dash)
    assert qualities[0]["label"].startswith("480P")
    assert qualities[0]["qn"] == 32

    unknown = cast_mod.build_qualities({"video": [{"id": 9999, "codecs": "avc1", "height": 720}]})
    assert unknown[0]["label"] == "720P"


def test_build_qualities_ignores_junk_tracks():
    dash = {"video": [{"id": 0, "baseUrl": "https://cdn/x.m4s"}, {"id": "abc"}, {"id": 64}]}
    qualities = cast_mod.build_qualities(dash)
    assert [q["qn"] for q in qualities] == [64]


def test_cast_quality_falls_back_to_nearest_lower_quality():
    dash = {
        "video": [
            {"id": 80, "codecs": "avc1", "height": 1080, "baseUrl": "https://cdn/80"},
            {"id": 64, "codecs": "avc1", "height": 720, "baseUrl": "https://cdn/64"},
        ]
    }
    qualities = cast_mod.build_qualities(dash)
    chosen = cast_mod.choose_quality(qualities, 74)
    assert chosen["qn"] == 64


async def test_cast_options_returns_direct_member_preview(settings, monkeypatch):
    service = cast_mod.CastService(settings, None)

    async def preview_playurl(bvid, cid, ep_id=0, bangumi=False):
        assert bvid == "BV1example"
        assert cid == 99
        assert ep_id == 7332814
        assert bangumi is True
        return {
            "dash": False,
            "bangumi": True,
            "isPreview": True,
            "durl": [
                {
                    "id": 32,
                    "quality": 32,
                    "rawUrl": "https://upos-sz.bilivideo.com/preview.mp4",
                    "url": "/media?u=preview",
                    "size": 1200,
                }
            ],
        }

    async def reject_unused(*args, **kwargs):
        raise AssertionError("PGC must use the video service")

    monkeypatch.setattr(service, "_playurl", preview_playurl)
    result = await service.options("BV1example", 99, ep_id=7332814, bangumi=True)
    item = result["qualities"][0]
    assert result["preview"] is True
    assert item["mode"] == "direct"
    assert item["preview"] is True
    assert item["url"].startswith("/media/bili?u=")
    assert "预览" in item["label"]


def test_session_key_roundtrip():
    key = cast_mod.session_key("BV1xx411c7mD", 123, 80)
    assert key == "BV1xx411c7mD.123.80"
    assert cast_mod.parse_key(key) == ("BV1xx411c7mD", 123, 80)


def test_parse_key_rejects_garbage():
    for bad in ("nope", "a.b", "BV1.1.1.1", "BV.abc.80"):
        try:
            cast_mod.parse_key(bad)
        except cast_mod.CastError:
            continue
        raise AssertionError(f"{bad} 应该被拒绝")


def test_rewrite_playlist_signs_segments():
    text = "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:5.0,\nseg00000.ts\n#EXTINF:5.0,\nseg00001.ts?x=1\n"
    out = cast_mod.rewrite_playlist(text, "deadbeef")
    assert "seg00000.ts?sig=deadbeef" in out
    assert "seg00001.ts?x=1&sig=deadbeef" in out

    assert "#EXTINF:5.0," in out
    assert out.startswith("#EXTM3U")


def test_rewrite_playlist_keeps_blank_lines():
    out = cast_mod.rewrite_playlist("#EXTM3U\n\nseg0.ts\n", "s")
    assert out.splitlines()[1] == ""
    assert out.endswith("\n")


async def test_options_endpoint_rejects_bad_signature(api):
    resp = await api.get("/api/cast/BV1xx411c7mD.1.80/index.m3u8?sig=wrong")
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "cast_denied"


async def test_segment_endpoint_rejects_bad_signature(api):
    resp = await api.get("/api/cast/BV1xx411c7mD.1.80/seg00000.ts?sig=wrong")
    assert resp.status_code == 403


async def test_segment_endpoint_rejects_bad_extension(app, api):
    from app.cast import signed_key

    key = "BV1xx411c7mD.1.80"
    sig = signed_key(app.state.settings.secret_key, "BV1xx411c7mD", 1, 80)
    resp = await api.get(f"/api/cast/{key}/evil.sh?sig={sig}")
    assert resp.status_code == 400


async def test_segment_endpoint_waits_for_not_yet_ready_file(app, api, monkeypatch):
    service = app.state.cast
    key = "BV1xx411c7mD.20.80"
    workdir = Path(service._root) / key
    workdir.mkdir(parents=True, exist_ok=True)

    class Proc:
        returncode = None

        def poll(self):
            return self.returncode

    proc = Proc()
    path = workdir / "seg00000.ts"
    service._sessions[key] = {"key": key, "dir": workdir, "proc": proc, "usedAt": time.time()}
    sleeps = 0

    async def fake_sleep(_seconds):
        nonlocal sleeps
        sleeps += 1
        if sleeps == 1:
            path.write_bytes(b"segment")

    monkeypatch.setattr(cast_mod.asyncio, "sleep", fake_sleep)
    sig = cast_mod.signed_key(app.state.settings.secret_key, "BV1xx411c7mD", 20, 80)

    resp = await api.get(f"/api/cast/{key}/seg00000.ts?sig={sig}")

    assert resp.status_code == 200, resp.text
    assert resp.content == b"segment"
    assert sleeps >= 1
    service.close_all()


async def test_wait_segment_returns_retryable_404_when_process_is_still_running(settings, tmp_path):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    key = "BV1xx411c7mD.21.80"
    workdir = Path(service._root) / key
    workdir.mkdir(parents=True, exist_ok=True)

    class Proc:
        def poll(self):
            return None

    service._sessions[key] = {"key": key, "dir": workdir, "proc": Proc(), "usedAt": time.time()}

    with pytest.raises(cast_mod.CastSegmentError) as caught:
        await service.wait_segment(key, "seg00000.ts", timeout=0)

    assert caught.value.status_code == 404
    assert caught.value.code == "cast_no_segment"
    service.close_all()


async def test_wait_segment_recovers_partial_file_without_deleting_playlist(settings, monkeypatch, tmp_path):
    service = cast_mod.CastService(settings, None, root=tmp_path / "cast")
    key = "BV1xx411c7mD.22.80"
    workdir = Path(service._root) / key
    workdir.mkdir(parents=True, exist_ok=True)
    playlist = workdir / "index.m3u8"
    playlist.write_text("#EXTM3U\n#EXTINF:4,\nseg00000.ts\n", encoding="utf-8")
    segment = workdir / "seg00000.ts"
    segment.write_bytes(b"partial")

    class Proc:
        def __init__(self, code):
            self.returncode = code
            self.stderr = None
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

    old_proc = Proc(1)
    replacement_proc = Proc(0)
    service._sessions[key] = {
        "key": key,
        "dir": workdir,
        "proc": old_proc,
        "qn": 80,
        "label": "1080P 高清",
        "codec": "avc1",
        "duration": 10,
        "videoCandidates": ["https://cdn.example.com/v80.m4s"],
        "videoCandidateIndex": 0,
        "epId": 0,
        "bangumi": False,
        "usedAt": time.time(),
    }

    async def fake_playurl(bvid, cid, **kwargs):
        return _dash_payload()

    def fake_popen(cmd, **kwargs):
        assert any("append_list" in item for item in cmd)
        assert "-start_number" in cmd
        segment.write_bytes(b"complete")
        return replacement_proc

    service._playurl = fake_playurl
    monkeypatch.setattr(cast_mod.subprocess, "Popen", fake_popen)

    result = await service.wait_segment(key, "seg00000.ts", timeout=0.2)

    assert result == segment
    assert segment.read_bytes() == b"complete"
    assert playlist.read_text(encoding="utf-8") == "#EXTM3U\n#EXTINF:4,\nseg00000.ts\n"
    assert old_proc.waited is True
    service.close_all()
    assert not workdir.exists()


async def test_cast_options_reports_upstream_error(app, api, monkeypatch):
    service = app.state.cast

    async def boom(bvid, cid, **kwargs):
        raise cast_mod.CastError("这个视频没有可投屏的 DASH 音视频轨")

    monkeypatch.setattr(service, "options", boom)
    resp = await api.get("/api/video/BV1xx411c7mD/cast/options?cid=1")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "cast_unavailable"


async def test_cast_options_shape(app, api, monkeypatch):
    service = app.state.cast

    seen = {}

    async def fake(bvid, cid, **kwargs):
        seen.update(kwargs)
        return {
            "qualities": [
                {"qn": 80, "label": "1080P 高清", "width": 1920, "height": 1080, "size": 100, "sizeExact": True}
            ],
            "loggedIn": False,
            "audioId": 30280,
            "note": "服务端把 DASH 音视频轨直封成 HLS",
        }

    monkeypatch.setattr(service, "options", fake)
    monkeypatch.setattr(service, "playlist_url", lambda bvid, cid, qn: f"/api/cast/{bvid}.{cid}.{qn}/index.m3u8?sig=x")
    resp = await api.get("/api/video/BV1xx411c7mD/cast/options", params={"cid": 1, "ep_id": 7332814, "bangumi": True})
    assert resp.status_code == 200
    body = resp.json()
    item = body["qualities"][0]
    assert item["qn"] == 80 and item["mode"] == "remux"
    assert item["url"].startswith("/api/cast/")
    assert "不转码" in item["desc"]
    assert seen == {"ep_id": 7332814, "bangumi": True}
