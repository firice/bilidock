from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.bili import video as video_service
from app.bili.errors import NotFoundError, RiskControlError, UpstreamError

BV = "BV1xx411c7mD"
BANGUMI_BV = "BV1Wb411K7u6"
CDN = "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/a/b/c"


class StubClient:
    logged_in = False

    def __init__(self) -> None:
        self.routes: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.settings = SimpleNamespace(secret_key="unit-test-secret")

    def on(self, url: str, match: dict[str, Any] | None = None, *payloads: Any) -> StubClient:
        self.routes.append({"url": url, "match": dict(match or {}), "payloads": list(payloads), "index": 0})
        return self

    async def get_json(self, url: str, *, params: Any = None, wbi: bool = False, what: str = "", **_kwargs: Any) -> Any:
        query = dict(params or {})
        self.calls.append({"url": url, "params": query, "wbi": wbi, "what": what})
        for route in self.routes:
            if route["url"] != url:
                continue
            if any(str(query.get(key)) != str(value) for key, value in route["match"].items()):
                continue
            payloads = route["payloads"]
            if not payloads:
                raise AssertionError(f"no canned payload left for {url}")
            payload = payloads[min(route["index"], len(payloads) - 1)]
            route["index"] += 1
            if isinstance(payload, Exception):
                raise payload
            return payload
        raise AssertionError(f"unexpected upstream call: {url} {query}")

    async def get_external_json(self, url: str, *, params: Any = None, what: str = "", **_kwargs: Any) -> Any:
        return await self.get_json(url, params=params, wbi=False, what=what)

    def urls(self) -> list[str]:
        return [call["url"] for call in self.calls]


def view_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "bvid": BV,
        "aid": 170001,
        "cid": 111,
        "title": "普通视频",
        "pic": "https://i0.hdslb.com/bfs/archive/a.jpg",
        "desc": "desc",
        "duration": 600,
        "pubdate": 1700000000,
        "ctime": 1700000000,
        "owner": {"mid": 7, "name": "UP"},
        "stat": {"view": 10, "danmaku": 2, "reply": 1, "favorite": 1, "coin": 1, "share": 1, "like": 1},
        "pages": [{"cid": 111, "page": 1, "part": "P1", "duration": 600}],
        "rights": {},
    }
    data.update(overrides)
    return data


def bangumi_view_data(**overrides: Any) -> dict[str, Any]:
    data = view_data(
        bvid=BANGUMI_BV,
        aid=49109190,
        cid=126679498,
        title="【4月】鬼灭之刃 02",
        pages=[{"cid": 126679498, "page": 1, "part": "P1", "duration": 1426}],
        redirect_url="https://www.bilibili.com/bangumi/play/ep267852",
        rights={"pay": 1},
    )
    data.update(overrides)
    return data


def dash_payload(*, duration: int = 600, preview: bool = False) -> dict[str, Any]:
    video = [
        {
            "id": quality,
            "baseUrl": f"{CDN}/{quality}-1-30080.m4s",
            "bandwidth": quality * 1000,
            "codecid": 7,
            "codecs": "avc1.64001F",
            "width": 1920,
            "height": 1080,
        }
        for quality in (80, 64, 32)
    ]
    audio = [
        {
            "id": audio_id,
            "baseUrl": f"{CDN}/{audio_id}.m4s",
            "bandwidth": 200000,
            "codecid": 0,
            "codecs": "mp4a.40.2",
        }
        for audio_id in (30280, 30216)
    ]
    return {
        "code": 0,
        "data": {
            "dash": {"duration": duration, "video": video, "audio": audio},
            "accept_quality": [80, 64, 32],
            "is_preview": 1 if preview else 0,
        },
    }


def durl_payload(*, quality: int = 64, size: int = 415880138, fmt: str = "mp4720") -> dict[str, Any]:
    return {
        "code": 0,
        "data": {
            "durl": [
                {
                    "url": f"{CDN}/{quality}-1-192.mp4?deadline=9999999999",
                    "backup_url": [f"{CDN}/{quality}-1-192-bak.mp4"],
                    "size": size,
                    "length": 3481088,
                    "quality": quality,
                }
            ],
            "format": fmt,
            "quality": quality,
            "timelength": 3481088,
            "accept_quality": [64, 16],
            "accept_description": ["高清 720P", "流畅 360P"],
        },
    }


def pgc_preview_payload() -> dict[str, Any]:
    return {
        "code": 0,
        "result": {
            "play_check": {"play_detail": "PLAY_PREVIEW"},
            "video_info": {
                "durl": [
                    {
                        "url": f"{CDN}/126679498_da9-1-416.mp4",
                        "backup_url": [],
                        "size": 23841384,
                        "length": 360193,
                        "quality": 32,
                    }
                ],
                "is_preview": 1,
                "format": "mp4",
                "quality": 32,
                "timelength": 1425298,
                "accept_quality": [112, 80, 64, 32],
            },
        },
    }


def pgc_dash_payload() -> dict[str, Any]:
    return {
        "code": 0,
        "result": {
            "play_check": {"play_detail": "PLAY_WHOLE"},
            "video_info": {
                "dash": dash_payload(duration=1426)["data"]["dash"],
                "is_preview": 0,
                "timelength": 1425213,
                "accept_quality": [112, 80, 64],
            },
        },
    }


async def test_view_falls_back_to_legacy_endpoint(settings):
    client = (
        StubClient()
        .on(video_service.VIEW_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_LEGACY_URL, None, {"code": 0, "data": view_data()})
    )

    data = await video_service.get_view(client, BV)

    assert data["title"] == "普通视频"
    assert client.urls() == [video_service.VIEW_URL, video_service.VIEW_LEGACY_URL]


async def test_view_falls_back_to_view_detail_payload(settings):
    client = (
        StubClient()
        .on(video_service.VIEW_URL, None, UpstreamError("视频信息: 风控"))
        .on(video_service.VIEW_LEGACY_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_DETAIL_URL, None, {"code": 0, "data": {"View": view_data()}})
    )

    data = await video_service.get_view(client, BV)

    assert data["aid"] == 170001
    assert client.urls() == [video_service.VIEW_URL, video_service.VIEW_LEGACY_URL, video_service.VIEW_DETAIL_URL]


async def test_view_does_not_fall_back_when_primary_succeeds(settings):
    client = StubClient().on(video_service.VIEW_URL, None, {"code": 0, "data": view_data()})

    await video_service.get_view(client, BV)

    assert client.urls() == [video_service.VIEW_URL]


async def test_view_raises_first_error_when_every_route_fails(settings):
    client = (
        StubClient()
        .on(video_service.VIEW_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_LEGACY_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_DETAIL_URL, None, NotFoundError("啥都木有"))
    )

    with pytest.raises(NotFoundError):
        await video_service.get_view(client, BV)


async def test_detail_marks_bangumi_episode(settings):
    client = (
        StubClient()
        .on(video_service.VIEW_URL, None, {"code": 0, "data": bangumi_view_data()})
        .on(video_service.TAG_URL, None, {"code": 0, "data": []})
        .on(video_service.RELATED_URL, None, {"code": 0, "data": []})
    )

    detail = await video_service.get_detail(client, settings, BANGUMI_BV)

    assert detail["bangumi"] is True
    assert detail["epId"] == 267852
    assert detail["isPaid"] is True


async def test_detail_keeps_contract_for_plain_video(settings):
    client = (
        StubClient()
        .on(video_service.VIEW_URL, None, {"code": 0, "data": view_data()})
        .on(video_service.TAG_URL, None, {"code": 0, "data": []})
        .on(video_service.RELATED_URL, None, {"code": 0, "data": []})
    )

    detail = await video_service.get_detail(client, settings, BV)

    assert detail["bangumi"] is False
    assert detail["epId"] == 0
    for key in ("bvid", "aid", "cid", "title", "cover", "desc", "owner", "stat", "pages", "tags"):
        assert key in detail


async def test_playurl_primary_success_keeps_old_behaviour(settings):
    client = StubClient().on(video_service.PLAYURL_URL, None, dash_payload())

    play = await video_service.get_playurl(client, settings, BV, 111)

    assert client.urls() == [video_service.PLAYURL_URL]
    assert play["dash"] is True
    assert play["source"] == "ugc"
    assert len(play["qualities"]) == 3
    assert len(play["audios"]) == 2
    assert play["durl"] == []
    assert play["qualities"][0]["url"].startswith("/media/bili?u=")
    assert play["audios"][0]["rawBackupUrls"] == []


async def test_historical_bv_stays_on_ugc_path(settings):
    client = (
        StubClient()
        .on(video_service.PLAYURL_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_URL, None, {"code": 0, "data": view_data()})
        .on(video_service.PLAYURL_LEGACY_URL, None, durl_payload())
    )
    play = await video_service.get_playurl(client, settings, BANGUMI_BV, 126679498)
    assert client.urls() == [video_service.PLAYURL_URL, video_service.VIEW_URL, video_service.PLAYURL_LEGACY_URL]
    assert play["source"] == "ugc-lean"
    assert play.get("bangumi") is not True


async def test_playurl_risk_voucher_falls_back_to_lean_route(settings):
    client = (
        StubClient()
        .on(video_service.PLAYURL_URL, None, {"code": 0, "data": {"v_voucher": "voucher-token"}})
        .on(video_service.VIEW_URL, None, {"code": 0, "data": view_data()})
        .on(video_service.PLAYURL_LEGACY_URL, {"platform": "html5"}, durl_payload())
        .on(video_service.PLAYURL_LEGACY_URL, None, dash_payload())
    )

    play = await video_service.get_playurl(client, settings, BV, 111)

    assert play["source"] == "ugc-lean"
    assert play["dash"] is True
    assert len(play["qualities"]) == 3
    lean_call = next(call for call in client.calls if call["url"] == video_service.PLAYURL_LEGACY_URL)
    assert lean_call["wbi"] is False
    assert "web_location" not in lean_call["params"]
    assert not any(key.startswith("dm_img") for key in lean_call["params"])


async def test_playurl_uses_html5_progressive_as_last_resort(settings):
    client = (
        StubClient()
        .on(video_service.PLAYURL_URL, None, UpstreamError("播放地址: 没有可用的播放地址"))
        .on(video_service.VIEW_URL, None, {"code": 0, "data": view_data()})
        .on(video_service.PLAYURL_LEGACY_URL, {"platform": "html5"}, durl_payload())
        .on(video_service.PLAYURL_LEGACY_URL, None, UpstreamError("播放地址: 没有可用的播放地址"))
    )

    play = await video_service.get_playurl(client, settings, BV, 111)

    assert play["source"] == "html5"
    assert play["dash"] is False
    assert play["durl"][0]["rawUrl"].startswith(CDN)
    assert play["durl"][0]["rawBackupUrls"] == [f"{CDN}/64-1-192-bak.mp4"]
    assert play["format"] == "mp4720"


async def test_playurl_bangumi_flag_goes_straight_to_pgc(settings):
    client = StubClient().on(video_service.PGC_PLAYURL_URL, None, pgc_dash_payload())

    play = await video_service.get_playurl(client, settings, BANGUMI_BV, 126679498, bangumi=True, ep_id=267852)

    assert client.urls() == [video_service.PGC_PLAYURL_URL]
    assert client.calls[0]["params"]["ep_id"] == 267852
    assert play["dash"] is True
    assert play["bangumi"] is True
    assert len(play["qualities"]) == 3
    assert play["source"] == "pgc"


async def test_playurl_pgc_durl_respects_full_playback_flag(settings):
    payload = pgc_preview_payload()
    payload["result"]["play_check"] = {"play_detail": "PLAY_WHOLE"}
    payload["result"]["video_info"]["is_preview"] = 0
    client = StubClient().on(video_service.PGC_PLAYURL_URL, None, payload)

    play = await video_service.get_playurl(client, settings, BANGUMI_BV, 126679498, bangumi=True)

    assert play["dash"] is False
    assert play["isPreview"] is False
    assert play["source"] == "pgc"


async def test_playurl_paid_content_reports_membership_not_missing(settings):
    client = (
        StubClient()
        .on(video_service.PLAYURL_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_URL, None, {"code": 0, "data": bangumi_view_data()})
        .on(video_service.PGC_PLAYURL_URL, None, {"code": 0, "result": {"video_info": {}}})
        .on(video_service.PLAYURL_LEGACY_URL, None, NotFoundError("啥都木有"))
    )

    with pytest.raises(UpstreamError) as excinfo:
        await video_service.get_playurl(client, settings, BANGUMI_BV, 126679498)

    assert excinfo.value.code == -10403
    assert "大会员" in excinfo.value.message


async def test_playurl_keeps_risk_error_when_every_route_is_blocked(settings):
    blocked = RiskControlError()
    client = (
        StubClient()
        .on(video_service.PLAYURL_URL, None, blocked)
        .on(video_service.VIEW_URL, None, {"code": 0, "data": view_data()})
        .on(video_service.PLAYURL_LEGACY_URL, None, blocked)
    )

    with pytest.raises(RiskControlError):
        await video_service.get_playurl(client, settings, BV, 111)


async def test_progressive_returns_single_muxed_mp4(settings):
    client = StubClient().on(video_service.PLAYURL_LEGACY_URL, None, durl_payload())

    stream = await video_service.get_progressive(client, settings, BV, 111)

    assert stream["url"].startswith("/media/bili?u=")
    assert stream["quality"] == 64
    assert stream["format"] == "mp4720"
    assert stream["size"] == 415880138
    assert stream["source"] == "html5"
    assert stream["desc"] == "高清 720P"
    assert stream["isPreview"] is False
    call = client.calls[0]
    assert call["params"]["platform"] == "html5"
    assert call["params"]["fnval"] == 1
    assert call["params"]["qn"] == 64


async def test_progressive_uses_pgc_preview_for_bangumi(settings):
    client = (
        StubClient()
        .on(video_service.PLAYURL_LEGACY_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_URL, None, {"code": 0, "data": bangumi_view_data()})
        .on(video_service.PGC_PLAYURL_URL, None, pgc_preview_payload())
    )

    stream = await video_service.get_progressive(client, settings, BANGUMI_BV, 126679498)

    assert stream["source"] == "pgc"
    assert stream["isPreview"] is True
    assert stream["url"].startswith("/media/bili?u=")


async def test_progressive_raises_when_nothing_playable(settings):
    client = (
        StubClient()
        .on(video_service.PLAYURL_LEGACY_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_URL, None, {"code": 0, "data": view_data()})
    )

    with pytest.raises(UpstreamError) as excinfo:
        await video_service.get_progressive(client, settings, BV, 111)

    assert excinfo.value.code == -10403


def test_quality_desc_prefers_bilibili_labels(settings):
    assert video_service.quality_desc(64, [64, 16], ["高清 720P", "流畅 360P"]) == "高清 720P"
    assert video_service.quality_desc(80, [64], []) == "高清 1080P"


def test_expires_hint_derived_from_deadline():
    hint = video_service.expires_hint(f"{CDN}/x.mp4?deadline=9999999999")
    assert "分钟内有效" in hint
    assert video_service.expires_hint(f"{CDN}/x.mp4") == ""


async def test_formats_exposes_progressive_single_file(app, api):
    stub = (
        StubClient()
        .on(video_service.PLAYURL_URL, None, dash_payload())
        .on(video_service.PLAYURL_LEGACY_URL, None, durl_payload())
    )
    app.state.bili = stub

    response = await api.get(f"/api/video/{BV}/formats", params={"cid": 111})

    assert response.status_code == 200
    body = response.json()
    for key in (
        "bvid",
        "cid",
        "duration",
        "dash",
        "videos",
        "audios",
        "durl",
        "acceptQuality",
        "isPreview",
        "isLogin",
        "recommended",
    ):
        assert key in body
    progressive = body["progressive"]
    assert progressive["quality"] == 64
    assert progressive["format"] == "mp4720"
    assert progressive["size"] == 415880138

    assert progressive["sizeExact"] is True
    assert progressive["source"] == "html5"
    assert progressive["desc"]
    assert progressive["url"].startswith("/media/bili?u=")
    assert "bilivideo" not in progressive["url"]


async def test_sponsor_segments_normalize_and_filter_upstream_data():
    client = StubClient().on(
        video_service.SPONSOR_URL,
        {"videoID": BV},
        [
            {"segment": [10, 20], "category": "sponsor"},
            {"segment": [20, 20], "category": "empty"},
            {"segment": [-1, 4], "category": "negative"},
            {"segment": ["bad", 8], "category": "bad"},
            {"segment": [30, float("inf")], "category": "infinite"},
            "invalid",
        ],
    )

    result = await video_service.get_sponsor_segments(client, BV)
    assert client.calls == [
        {
            "url": "https://bsb.wuyuan.dev/api/skipSegments",
            "params": {
                "videoID": BV,
                "categories": json.dumps(video_service.SPONSOR_API_CATEGORIES, separators=(",", ":")),
            },
            "wbi": False,
            "what": "标记服务",
        }
    ]
    assert result == [{"start": 10.0, "end": 20.0, "category": "sponsor"}]


async def test_sponsor_segments_fall_back_after_empty_server_response(monkeypatch):
    async def allow_test_endpoint(*args, **kwargs):
        return None

    monkeypatch.setattr(video_service, "validate_remote_url", allow_test_endpoint)
    primary = "https://primary.example/api/skipSegments"
    fallback = "https://fallback.example/api/skipSegments"
    client = (
        StubClient()
        .on(primary, {"videoID": BV}, [])
        .on(
            fallback,
            {"videoID": BV},
            [{"segment": [20, 30], "category": "intro"}],
        )
    )

    result = await video_service.get_sponsor_segments(client, BV, servers=[primary, fallback], categories=["intro"])

    assert [call["url"] for call in client.calls] == [primary, fallback]
    assert all(call["params"]["categories"] == '["intro"]' for call in client.calls)
    assert result == [{"start": 20.0, "end": 30.0, "category": "intro"}]


async def test_sponsor_segments_skip_requests_when_no_category_is_selected():
    client = StubClient()

    result = await video_service.get_sponsor_segments(client, BV, servers=[video_service.SPONSOR_URL], categories=[])

    assert result == []
    assert client.calls == []


async def test_sponsor_segments_timeout_returns_empty():
    class SlowClient:
        async def get_external_json(self, *args, **kwargs):
            import asyncio

            await asyncio.sleep(5.1)
            return [{"segment": [1, 2]}]

    result = await video_service.get_sponsor_segments(SlowClient(), BV)
    assert result == []


async def test_formats_keeps_working_when_no_progressive_stream(app, api):
    stub = (
        StubClient()
        .on(video_service.PLAYURL_URL, None, dash_payload())
        .on(video_service.PLAYURL_LEGACY_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_URL, None, {"code": 0, "data": view_data()})
    )
    app.state.bili = stub

    response = await api.get(f"/api/video/{BV}/formats", params={"cid": 111})

    assert response.status_code == 200
    body = response.json()
    assert body["progressive"] is None
    assert body["dash"] is True
    assert len(body["videos"]) == 3
    assert body["videos"][0]["url"].startswith("/media/bili?u=")


async def test_formats_reuses_durl_from_playurl_for_bangumi_preview(app, api):
    stub = (
        StubClient()
        .on(video_service.PLAYURL_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_URL, None, {"code": 0, "data": bangumi_view_data()})
        .on(video_service.PGC_PLAYURL_URL, None, pgc_preview_payload())
    )
    app.state.bili = stub

    response = await api.get(
        f"/api/video/{BANGUMI_BV}/formats", params={"cid": 126679498, "bangumi": 1, "ep_id": 267852}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["dash"] is False
    assert body["isPreview"] is True
    assert body["bangumi"] is True
    assert body["source"] == "pgc"
    assert body["progressive"]["source"] == "pgc"
    assert body["progressive"]["quality"] == 32


async def test_progressive_endpoint_returns_proxied_link(app, api):
    stub = StubClient().on(video_service.PLAYURL_LEGACY_URL, None, durl_payload())
    app.state.bili = stub

    response = await api.get(f"/api/video/{BV}/progressive", params={"cid": 111, "qn": 64})

    assert response.status_code == 200
    body = response.json()
    assert body["url"].startswith("/media/bili?u=")
    assert body["quality"] == 64
    assert body["format"] == "mp4720"
    assert body["size"] == 415880138
    assert body["source"] == "html5"
    assert body["desc"] == "高清 720P"
    assert body["expiresHint"]
    assert body["isPreview"] is False


async def test_progressive_endpoint_reports_409_when_nothing_playable(app, api):
    stub = (
        StubClient()
        .on(video_service.PLAYURL_LEGACY_URL, None, NotFoundError("啥都木有"))
        .on(video_service.VIEW_URL, None, {"code": 0, "data": view_data()})
    )
    app.state.bili = stub

    response = await api.get(f"/api/video/{BV}/progressive", params={"cid": 111})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == -10403
    assert "mp4" in error["message"]
