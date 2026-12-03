from __future__ import annotations

from typing import Any

import pytest

from app.bili import live as live_service

G_QN_DESC = [
    {"qn": 30000, "desc": "杜比"},
    {"qn": 20000, "desc": "4K"},
    {"qn": 15000, "desc": "2K"},
    {"qn": 10000, "desc": "原画"},
    {"qn": 400, "desc": "蓝光"},
    {"qn": 250, "desc": "超清"},
    {"qn": 150, "desc": "高清"},
    {"qn": 80, "desc": "流畅"},
]


class RecordingClient:
    def __init__(self, responses: dict[str, dict[str, Any]], *, logged_in: bool = False):
        self.responses = responses
        self.logged_in = logged_in
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def get_json(self, url: str, *, params: dict[str, Any] | None = None, **_kwargs: Any) -> dict[str, Any]:
        self.calls.append((url, dict(params or {})))
        return self.responses[url]

    def params_for(self, url: str) -> dict[str, Any]:
        return next(params for called, params in self.calls if called == url)


def room_payload(room_id: int = 6, live_status: int = 1) -> dict[str, Any]:
    return {
        "code": 0,
        "data": {
            "by_room_ids": {
                str(room_id): {
                    "room_id": room_id,
                    "short_id": 0,
                    "uid": 5,
                    "title": "直播标题",
                    "cover": "https://i0.hdslb.com/room.jpg",
                    "keyframe": "https://i0.hdslb.com/key.jpg",
                    "uname": "主播",
                    "online": 1234,
                    "attention": 5678,
                    "live_status": live_status,
                    "live_time": "2026-12-01 10:00:00",
                    "description": "简介",
                    "area_v2_name": "虚拟主播",
                    "parent_area_name": "虚拟主播",
                }
            }
        },
    }


def play_payload(
    current_qn: int = 250,
    *,
    brief_desc: str = "720P",
    master_url: str | None = None,
    with_flv: bool = True,
) -> dict[str, Any]:

    def codec(base_url: str, extra: str) -> dict[str, Any]:
        return {
            "codec_name": "avc",
            "current_qn": current_qn,
            "accept_qn": [],
            "base_url": base_url,
            "url_info": [{"host": "https://cn-live.bilivideo.com", "extra": extra}],
            "media_base_desc": {"brief_desc": {"desc": brief_desc}},
        }

    streams: list[dict[str, Any]] = [
        {
            "protocol_name": "http_hls",
            "format": [
                {
                    "format_name": "ts",
                    "codec": [codec("/live-bvc/123/live_6.m3u8", "?expires=1&token=ts")],
                    "master_url": None,
                },
                {
                    "format_name": "fmp4",
                    "codec": [codec("/live-bvc/123/live_6_fmp4.m3u8", "?expires=3&token=fmp4")],
                    "master_url": master_url,
                },
            ],
        }
    ]
    if with_flv:
        streams.append(
            {
                "protocol_name": "http_stream",
                "format": [
                    {
                        "format_name": "flv",
                        "codec": [codec("/live-bvc/123/live_6.flv", "?expires=2&token=flv")],
                    }
                ],
            }
        )
    return {
        "code": 0,
        "data": {
            "room_id": 6,
            "live_status": 1,
            "playurl_info": {
                "cid": 123,
                "g_qn_desc": [dict(item) for item in G_QN_DESC],
                "playurl": {"stream": streams},
            },
        },
    }


def make_client(
    *, logged_in: bool = False, current_qn: int = 250, brief_desc: str = "720P", master_url: str | None = None
) -> RecordingClient:
    return RecordingClient(
        {
            live_service.ROOM_INFO_URL: room_payload(),
            live_service.PLAY_INFO_URL: play_payload(current_qn, brief_desc=brief_desc, master_url=master_url),
        },
        logged_in=logged_in,
    )


def playurl_of(payload: dict[str, Any]) -> dict[str, Any]:
    return payload["data"]["playurl_info"]["playurl"]


def g_qn_desc_of(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return payload["data"]["playurl_info"]["g_qn_desc"]


def ts_url() -> str:
    return "https://cn-live.bilivideo.com/live-bvc/123/live_6.m3u8?expires=1&token=ts"


class TestQualityTable:
    def test_g_qn_desc_becomes_sorted_quality_table(self, settings):
        payload = play_payload(current_qn=10000, brief_desc="1080P")
        play = live_service._parse_play_info(
            playurl_of(payload), settings, logged_in=True, g_qn_desc=g_qn_desc_of(payload)
        )

        qualities = play["qualities"]
        assert [quality["qn"] for quality in qualities] == [30000, 20000, 15000, 10000, 400, 250, 150, 80]
        by_qn = {quality["qn"]: quality for quality in qualities}
        assert by_qn[10000] == {
            "qn": 10000,
            "desc": "原画",
            "label": "原画 1080P",
            "current": True,
            "available": True,
        }

        assert by_qn[400]["label"] == "蓝光"
        assert by_qn[400]["available"] is True
        assert by_qn[400]["current"] is False
        assert by_qn[20000]["available"] is False
        assert by_qn[20000]["current"] is False
        assert play["currentQn"] == 10000
        assert play["maxQn"] == 10000
        assert play["note"] == ""

    def test_qualities_ignore_empty_accept_qn(self, settings):
        payload = play_payload(current_qn=250)
        play = live_service._parse_play_info(playurl_of(payload), settings, g_qn_desc=g_qn_desc_of(payload))
        assert len(play["qualities"]) == len(G_QN_DESC)
        assert all(quality["desc"] for quality in play["qualities"])

    def test_quality_table_falls_back_to_playurl_g_qn_desc(self, settings):
        playurl = playurl_of(play_payload(current_qn=250))
        playurl["g_qn_desc"] = [{"qn": 80, "desc": "流畅"}]
        play = live_service._parse_play_info(playurl, settings)
        assert [quality["qn"] for quality in play["qualities"]] == [80]
        assert play["qualities"][0]["available"] is True


class TestLoginNote:
    async def test_anonymous_cap_reports_note(self, settings):
        client = make_client()
        item = await live_service.get_room(client, settings, 6)

        play = item["play"]
        assert play["currentQn"] == 250
        assert play["maxQn"] == 250
        assert "未登录" in play["note"]
        assert "原画" in play["note"]
        by_qn = {quality["qn"]: quality for quality in play["qualities"]}
        assert by_qn[250]["current"] is True
        assert by_qn[250]["available"] is True
        assert by_qn[250]["label"] == "超清 720P"
        assert by_qn[10000]["available"] is False
        assert by_qn[10000]["current"] is False

    def test_partial_cap_note_mentions_current_quality(self):
        note = live_service._quality_note(400, False, [{"qn": 400, "label": "蓝光"}])
        assert "蓝光" in note
        assert live_service._quality_note(10000, False, []) == ""

    async def test_logged_in_has_no_note(self, settings):
        client = make_client(logged_in=True, current_qn=10000, brief_desc="1080P")
        item = await live_service.get_room(client, settings, 6)

        play = item["play"]
        assert play["maxQn"] == 10000
        assert play["note"] == ""


class TestQnPassthrough:
    @pytest.mark.parametrize(("qn", "expected"), [(400, 400), (80, 80), (0, 0), (None, 10000)])
    async def test_qn_reaches_play_info_request(self, settings, qn, expected):
        client = make_client()
        await live_service.get_room(client, settings, 6, qn=qn)

        params = client.params_for(live_service.PLAY_INFO_URL)
        assert params["qn"] == expected
        assert params["room_id"] == 6


class TestPlayUrls:
    def test_ts_m3u8_is_assembled_when_master_url_missing(self, settings):
        play = live_service._parse_play_info(playurl_of(play_payload(current_qn=250)), settings)

        assert play["format"] == "hls"
        assert play["hlsRawUrl"] == ts_url()
        assert play["hlsUrl"].startswith("/media/hls?u=")

    def test_master_url_wins_over_ts_m3u8(self, settings):
        master = "https://cn-live.bilivideo.com/live-bvc/123/live_6_master.m3u8?expires=9"
        play = live_service._parse_play_info(playurl_of(play_payload(current_qn=250, master_url=master)), settings)

        assert play["hlsRawUrl"] == master
        assert play["hlsUrl"].startswith("/media/hls?u=")

    def test_flv_only_room_keeps_legacy_fields(self, settings):
        playurl = playurl_of(play_payload(current_qn=250))
        playurl["stream"] = [stream for stream in playurl["stream"] if stream["protocol_name"] == "http_stream"]
        play = live_service._parse_play_info(playurl, settings)

        assert play["format"] == "flv"
        assert play["hlsUrl"] == "" and play["hlsRawUrl"] == ""
        assert play["flvRawUrl"] == "https://cn-live.bilivideo.com/live-bvc/123/live_6.flv?expires=2&token=flv"
        assert play["flvUrl"].startswith("/media?u=")

    def test_no_play_url_raises_upstream_error(self, settings):
        from app.bili.errors import UpstreamError

        with pytest.raises(UpstreamError):
            live_service._parse_play_info({"stream": []}, settings)


class TestLiveRoute:
    async def test_route_forwards_qn(self, api, app):
        client = make_client()
        app.state.bili = client

        response = await api.get("/api/live/6", params={"qn": 400})

        assert response.status_code == 200
        body = response.json()
        assert body["roomId"] == 6
        assert body["play"]["currentQn"] == 250
        assert body["play"]["maxQn"] == 250
        assert body["play"]["note"]
        assert client.params_for(live_service.PLAY_INFO_URL)["qn"] == 400

    async def test_route_defaults_to_original_quality(self, api, app):
        client = make_client()
        app.state.bili = client

        assert (await api.get("/api/live/6")).status_code == 200

        assert client.params_for(live_service.PLAY_INFO_URL)["qn"] == 10000

    async def test_route_rejects_negative_qn(self, api, app):
        app.state.bili = make_client()

        response = await api.get("/api/live/6", params={"qn": -1})

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation"

    async def test_openapi_documents_qn(self, api):
        schema = (await api.get("/openapi.json")).json()
        parameters = schema["paths"]["/api/live/{room_id}"]["get"]["parameters"]
        qn = next(parameter for parameter in parameters if parameter["name"] == "qn")

        assert qn["required"] is False
        assert "画质" in qn["description"]
        minimums = [option.get("minimum") for option in qn["schema"].get("anyOf", []) if isinstance(option, dict)]
        assert 0 in minimums
