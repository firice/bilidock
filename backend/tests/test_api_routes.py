from __future__ import annotations

import socket

import httpx
import pytest

from app.media_token import image_proxied
from app.routers import bili_api


async def test_bili_routes_reject_invalid_playlist_and_empty_search(api: httpx.AsyncClient):
    playlist = await api.get("/api/playlist/fav/not-an-id")
    assert playlist.status_code == 422
    search = await api.get("/api/search", params={"q": "   "})
    assert search.status_code == 422


async def test_playlists_create_default_roundtrip(api: httpx.AsyncClient):
    listed = await api.get("/api/playlists")
    assert listed.status_code == 200
    assert listed.json()["items"]
    created = await api.post("/api/playlists", json={"name": "通勤音乐", "is_default": False})
    assert created.status_code == 200
    playlist = created.json()
    assert playlist["name"] == "通勤音乐"
    item = await api.post(
        f"/api/playlists/{playlist['id']}/items",
        json={"bvid": "BV1test", "cid": 11, "title": "音轨", "meta": {"source": "queue"}},
    )
    assert item.status_code == 200
    detail = await api.get(f"/api/playlists/{playlist['id']}")
    assert detail.json()["items"][0]["cid"] == 11
    assert detail.json()["items"][0]["meta"]["source"] == "queue"
    removed = await api.delete(f"/api/playlists/{playlist['id']}/items/BV1test", params={"cid": 11})
    assert removed.status_code == 200
    deleted = await api.delete(f"/api/playlists/{playlist['id']}")
    assert deleted.status_code == 200


async def test_health_reports_capabilities(api: httpx.AsyncClient):
    response = await api.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["name"] == "BiliDock"
    assert isinstance(body["ffmpeg"], bool)
    assert isinstance(body["ffprobe"], bool)
    assert body["asr"]["provider"] == "none"
    assert body["asr"]["available"] is False
    assert "reason" in body["asr"]


async def test_settings_defaults(api: httpx.AsyncClient):
    body = (await api.get("/api/settings")).json()
    assert body["loggedIn"] is False
    assert body["prefs"]["quality"] == 120
    assert body["prefs"]["danmaku"] is True
    assert body["prefs"]["sponsorCategories"] == [
        "sponsor",
        "selfpromo",
        "interaction",
        "intro",
        "outro",
        "preview",
        "filler",
        "music_offtopic",
        "poi_highlight",
        "exclusive_access",
        "chapter",
    ]
    assert body["prefs"]["sponsorServers"] == ["https://bsb.wuyuan.dev/api/skipSegments"]
    assert "languages" in body["asr"]


async def test_settings_partial_update_keeps_other_prefs(api: httpx.AsyncClient):
    first = await api.put("/api/settings", json={"quality": 80, "theme": "light"})
    assert first.status_code == 200
    prefs = first.json()["prefs"]
    assert prefs["quality"] == 80
    assert prefs["theme"] == "light"
    assert prefs["autoplay"] is True

    second = await api.put("/api/settings", json={"danmaku": False})
    prefs = second.json()["prefs"]
    assert prefs["danmaku"] is False
    assert prefs["quality"] == 80


async def test_settings_rejects_out_of_range_quality(api: httpx.AsyncClient):
    response = await api.put("/api/settings", json={"quality": 9999})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation"


async def test_settings_save_sponsor_categories_and_servers(api: httpx.AsyncClient):
    response = await api.put(
        "/api/settings",
        json={
            "sponsorCategories": ["intro", "sponsor", "intro"],
            "sponsorServers": [
                "https://backup.example/api/skipSegments/",
                "https://primary.example/api/skipSegments",
            ],
        },
    )

    assert response.status_code == 200
    prefs = response.json()["prefs"]
    assert prefs["sponsorCategories"] == ["intro", "sponsor"]
    assert prefs["sponsorServers"] == [
        "https://backup.example/api/skipSegments",
        "https://primary.example/api/skipSegments",
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {"sponsorCategories": ["unknown"]},
        {"sponsorServers": ["ftp://sponsor.example/api/skipSegments"]},
        {"sponsorServers": ["https://user:secret@sponsor.example/api/skipSegments"]},
        {"sponsorServers": ["https://sponsor.example:invalid/api/skipSegments"]},
    ],
)
async def test_settings_reject_invalid_sponsor_options(api: httpx.AsyncClient, payload: dict):
    response = await api.put("/api/settings", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation"


async def test_video_sponsor_route_uses_saved_preferences(api: httpx.AsyncClient, monkeypatch):
    captured = {}

    async def fake_segments(client, bvid, *, servers, categories):
        captured.update(bvid=bvid, servers=servers, categories=categories)
        return []

    monkeypatch.setattr(bili_api.video_service, "get_sponsor_segments", fake_segments)
    await api.put(
        "/api/settings",
        json={
            "sponsorCategories": ["intro"],
            "sponsorServers": ["https://mirror.example/api/skipSegments"],
        },
    )

    response = await api.get("/api/video/BV1xx411c7mD/sponsor")

    assert response.status_code == 200
    assert captured == {
        "bvid": "BV1xx411c7mD",
        "servers": ["https://mirror.example/api/skipSegments"],
        "categories": ["intro"],
    }


async def test_history_roundtrip(api: httpx.AsyncClient):
    payload = {
        "bvid": "BV1xx411c7mD",
        "cid": 123,
        "title": "测试视频",
        "cover": "/img?u=abc",
        "owner_name": "UP",
        "owner_mid": 7,
        "duration": 300,
        "progress": 42.5,
    }
    assert (await api.post("/api/history", json=payload)).json()["ok"] is True

    items = (await api.get("/api/history")).json()["items"]
    assert len(items) == 1
    assert items[0]["bvid"] == "BV1xx411c7mD"
    assert items[0]["cover"] == ""
    assert items[0]["progress"] == pytest.approx(42.5)

    payload["progress"] = 99
    await api.post("/api/history", json=payload)
    items = (await api.get("/api/history")).json()["items"]
    assert len(items) == 1
    assert items[0]["progress"] == pytest.approx(99)

    assert (await api.delete("/api/history/BV1xx411c7mD")).json()["ok"] is True
    assert (await api.get("/api/history")).json()["items"] == []


async def test_favorites_roundtrip(api: httpx.AsyncClient):
    body = {
        "bvid": "BV1xx411c7mD",
        "title": "收藏的视频",
        "cover": "/img?u=abc",
        "duration": 120,
        "cid": 99,
        "ep": "ep123",
        "bangumi": True,
        "owner": {"mid": 7, "name": "UP"},
    }
    added = await api.post("/api/favorites", json=body)
    assert added.json() == {"ok": True, "isFavorite": True}

    items = (await api.get("/api/favorites")).json()["items"]
    assert items[0]["bvid"] == "BV1xx411c7mD"
    assert items[0]["owner_name"] == "UP"
    assert items[0]["meta"]["cid"] == 99
    assert items[0]["meta"]["ep"] == "ep123"
    assert items[0]["meta"]["bangumi"] is True

    removed = await api.delete("/api/favorites/BV1xx411c7mD")
    assert removed.json() == {"ok": True, "isFavorite": False}
    assert (await api.get("/api/favorites")).json()["items"] == []


async def test_playlist_legacy_cover_is_normalised(api: httpx.AsyncClient):
    created = await api.post("/api/playlists", json={"name": "旧封面播放列表"})
    assert created.status_code == 200
    playlist_id = created.json()["id"]

    added = await api.post(
        f"/api/playlists/{playlist_id}/items",
        json={"bvid": "BV1xx411c7mD", "title": "旧图片", "cover": "/img?u=abc"},
    )
    assert added.status_code == 200
    assert added.json()["cover"] == ""

    detail = await api.get(f"/api/playlists/{playlist_id}")
    assert detail.json()["items"][0]["cover"] == ""

    summary = await api.get("/api/playlists")
    listed = next(item for item in summary.json()["items"] if item["id"] == playlist_id)
    assert "items" not in listed
    assert (await api.delete(f"/api/playlists/{playlist_id}")).json() == {"ok": True}


async def test_agent_manifest_lists_tools_and_workflows(api: httpx.AsyncClient):
    body = (await api.get("/api/agent/manifest")).json()
    names = {tool["function"]["name"] for tool in body["tools"]}
    assert names == {
        "bilibili_search",
        "bilibili_video_info",
        "bilibili_list_formats",
        "bilibili_download",
        "bilibili_transcribe",
        "bilibili_transcript",
    }
    workflows = {item["name"] for item in body["workflows"]}
    assert {"search_download", "video_to_transcript", "browse_collection"} <= workflows
    assert body["openapi"] == "/openapi.json"

    tools = (await api.get("/api/agent/tools")).json()["tools"]
    assert len(tools) == len(body["tools"])


async def test_unknown_api_path_returns_json_error(api: httpx.AsyncClient):
    response = await api.get("/api/definitely-not-a-route")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_media_proxy_rejects_bad_signature(api: httpx.AsyncClient, settings, monkeypatch):
    url = "https://cn-xxx.bilivideo.com/video.m4s"
    from app.media_token import proxied

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    signed = proxied(url, settings.secret_key)
    path, _, query = signed.partition("?")
    tampered = path + "?" + query.replace("sig=", "sig=deadbeef")
    response = await api.get(tampered)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "bad_signature"


async def test_hls_proxy_returns_502_when_upstream_connect_fails(api: httpx.AsyncClient, app, settings, monkeypatch):
    from app.media_token import proxied

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    async def fail_open_media(*args, **kwargs):
        raise httpx.ConnectError("reset")

    monkeypatch.setattr(app.state.bili, "open_media_pinned", fail_open_media, raising=False)
    response = await api.get(
        proxied("https://cn-xxx.bilivideo.com/video.m3u8", settings.secret_key, endpoint="/media/hls")
    )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream"


async def test_media_proxy_rejects_private_host(api: httpx.AsyncClient, settings):
    from app.media_token import proxied

    signed = proxied("http://127.0.0.1/secret.mp4", settings.secret_key)
    response = await api.get(signed)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_host"


async def test_bilibili_media_proxy_allows_partner_redirect_and_normalizes_iso_bmff_mime(
    api: httpx.AsyncClient, app, settings, monkeypatch
):
    from urllib.parse import urlsplit

    from app.media_token import BILIBILI_MEDIA_HOSTS, bilibili_media_proxied, proxied
    from app.url_security import UnsafeUrl

    start = "https://upos-sz-mirrorhw.bilivideo.com/audio.m4s"
    target = "https://zz10.yirujs.com/audio.m4s"
    opened = []
    closed_redirects = []

    class Redirect:
        status_code = 302
        headers = {"location": target}

        async def aclose(self):
            closed_redirects.append(True)

    class Upstream:
        status_code = 200
        headers = {"content-type": "application/json", "content-length": "12"}

        async def aiter_raw(self, _chunk_size):
            yield b"\x00\x00\x00\x20ftypiso5"

        async def aclose(self):
            return None

    async def open_media_pinned(url, range_header=None, *, allowed_hosts=None):
        host = urlsplit(url).hostname or ""
        opened.append((host, allowed_hosts))
        if host == "upos-sz-mirrorhw.bilivideo.com":
            return Redirect()
        if host.endswith("yirujs.com"):
            if allowed_hosts is not None and not any(
                host == suffix or host.endswith("." + suffix) for suffix in allowed_hosts
            ):
                raise UnsafeUrl("目标域名不在允许列表中")
            return Upstream()
        raise AssertionError(f"unexpected media host: {host}")

    monkeypatch.setattr(app.state.bili, "open_media_pinned", open_media_pinned, raising=False)
    generic = await api.get(proxied(start, settings.secret_key))
    assert generic.status_code == 200
    assert generic.content == b"\x00\x00\x00\x20ftypiso5"
    assert closed_redirects == [True]

    response = await api.get(bilibili_media_proxied(start, settings.secret_key))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("video/mp4")
    assert response.content == b"\x00\x00\x00\x20ftypiso5"
    assert BILIBILI_MEDIA_HOSTS is None
    assert opened[-2][0] == "upos-sz-mirrorhw.bilivideo.com"
    assert opened[-1][0] == "zz10.yirujs.com"
    assert opened[-1][1] == BILIBILI_MEDIA_HOSTS
    assert closed_redirects == [True, True]


async def test_image_proxy_requires_signature(api: httpx.AsyncClient):
    token = image_proxied("https://i0.hdslb.com/a.png", "unit-test-secret").split("&sig=", 1)[0]
    response = await api.get(token)
    assert response.status_code == 422


async def test_image_proxy_rejects_private_host(api: httpx.AsyncClient, settings):
    token = image_proxied("http://127.0.0.1/a.png", settings.secret_key)
    response = await api.get(token)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_host"


async def test_download_and_asr_job_lists_are_empty(api: httpx.AsyncClient):
    assert (await api.get("/api/download/jobs")).json()["items"] == []
    assert (await api.get("/api/asr/jobs")).json()["items"] == []


async def test_login_rejects_empty_sessdata(api: httpx.AsyncClient):
    response = await api.post("/api/auth/cookie", json={"sessdata": ""})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "missing_sessdata"


async def test_login_and_logout_flow(api: httpx.AsyncClient, fake_bili):
    cookies = {"sessdata": "abc", "bili_jct": "def", "dede_user_id": "42"}
    body = (await api.post("/api/auth/cookie", json=cookies)).json()
    assert body["user"]["loggedIn"] is True
    assert body["user"]["name"] == "tester"
    assert fake_bili.logged_in is True

    settings = (await api.get("/api/settings")).json()
    assert settings["loggedIn"] is True

    assert (await api.post("/api/auth/logout")).json()["ok"] is True
    assert fake_bili.logged_in is False


async def test_subtitle_export_requires_valid_format(api: httpx.AsyncClient):
    response = await api.get("/api/video/BV1xx411c7mD/subtitle/zh.exe", params={"cid": 1, "aid": 1})
    assert response.status_code in (400, 404, 422)


async def test_stream_and_audio_pass_bangumi_episode_id(api, monkeypatch):
    from app.bili import video as video_service

    calls = []

    async def fake_get_playurl(*args, **kwargs):
        calls.append(kwargs)
        return {
            "dash": True,
            "qualities": [{"id": 80, "url": "https://cdn/video.m4s", "bandwidth": 1}],
            "audios": [{"id": 30280, "url": "https://cdn/audio.m4s", "bandwidth": 2}],
        }

    monkeypatch.setattr(video_service, "get_playurl", fake_get_playurl)
    response = await api.get(
        "/api/video/BV1xx411c7mD/stream",
        params={"cid": 1, "type": "audio", "bangumi": "true", "ep_id": 267852},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert calls[0]["bangumi"] is True
    assert calls[0]["ep_id"] == 267852

    calls.clear()
    response = await api.get(
        "/api/video/BV1xx411c7mD/audio",
        params={"cid": 1, "bangumi": "true", "ep_id": 267852},
    )
    assert response.status_code == 200
    assert calls[0]["bangumi"] is True
    assert calls[0]["ep_id"] == 267852
