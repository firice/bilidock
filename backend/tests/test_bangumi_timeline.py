from __future__ import annotations

from types import SimpleNamespace

import httpx

from app.bili import bangumi as bangumi_service

RAW = {
    "code": 0,
    "result": [
        {
            "date": "12-04",
            "date_ts": 1796313600,
            "day_of_week": 4,
            "is_today": 1,
            "episodes": [
                {
                    "title": "好奇心俱乐部（ 第三季 ）",
                    "season_id": 324706,
                    "episode_id": 7332923,
                    "cover": "//i0.hdslb.com/bfs/bangumi/image/cover.jpg",
                    "pub_index": "第25话",
                    "pub_time": "12-04 19:00",
                    "pub_ts": 1796372400,
                    "published": 0,
                    "delay": 1,
                    "delay_reason": "制作进度调整",
                },
                {
                    "title": '<em class="keyword">测试</em>番剧',
                    "season_id": 324710,
                    "episode_id": 7333210,
                    "pub_index": "第1话",
                    "pub_ts": 1796372500,
                    "published": 1,
                },
            ],
        },
        {"date": "12-05", "date_ts": 1796400000, "day_of_week": 5, "is_today": 0, "episodes": []},
    ],
}


class _Client:
    def __init__(self, payload):
        self.payload = payload
        self.calls: list[dict] = []
        self.settings = SimpleNamespace(secret_key="unit-test-secret")

    async def get_json(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return self.payload


async def test_timeline_parses_days_and_episodes():
    client = _Client(RAW)
    data = await bangumi_service.get_timeline(client, before=0, after=3, types="1")
    assert data["count"] == 2
    assert [day["date"] for day in data["days"]] == ["12-04", "12-05"]
    first = data["days"][0]
    assert first["isToday"] is True
    assert first["dayOfWeek"] == 4
    ep = first["episodes"][0]
    assert ep["seasonId"] == 324706
    assert ep["epId"] == 7332923
    assert ep["pubIndex"] == "第25话"
    assert ep["delay"] is True
    assert ep["delayReason"] == "制作进度调整"

    assert ep["cover"].startswith("/img?u=")
    assert ep["seasonUrl"] == "/api/bangumi/324706"
    assert ep["epUrl"] == "/api/bangumi/ep/7332923"

    assert first["episodes"][1]["title"] == "测试番剧"


async def test_timeline_forwards_query_params():
    client = _Client({"result": []})
    await bangumi_service.get_timeline(client, before=2, after=5, types="1,2")
    params = client.calls[0]["params"]
    assert params == {"types": "1,2", "before": 2, "after": 5}


async def test_timeline_route(api: httpx.AsyncClient, monkeypatch):
    async def fake(client, before=0, after=3, types="1"):
        return {"days": [{"date": "12-04", "episodes": [], "isToday": True}], "count": 0, "types": types}

    monkeypatch.setattr(bangumi_service, "get_timeline", fake)
    res = await api.get("/api/bangumi/timeline?after=5&types=2")
    assert res.status_code == 200, res.text
    assert res.json()["types"] == "2"


async def test_timeline_route_rejects_bad_range(api: httpx.AsyncClient):
    res = await api.get("/api/bangumi/timeline?after=99")
    assert res.status_code == 422
