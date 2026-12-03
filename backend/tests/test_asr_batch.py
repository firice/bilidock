from __future__ import annotations

import httpx
import pytest


class FakeAsr:
    def __init__(self) -> None:
        self.started: list[dict] = []

    def start(self, payload: dict) -> dict:
        self.started.append(payload)
        return {
            "id": f"job{len(self.started)}",
            "kind": "asr",
            "status": "queued",
            "stage": "排队中",
            "message": "",
            "progress": 0.0,
            "payload": payload,
        }


@pytest.fixture()
def asr(app):
    fake = FakeAsr()
    app.state.asr = fake
    app.state.settings = app.state.settings.model_copy(update={"asr_provider": "xfyun"})
    return fake


@pytest.fixture()
def playlists(monkeypatch):
    from app.bili import playlist as playlist_service

    calls: list[tuple] = []
    pages = {
        1: {
            "items": [
                {"bvid": "BV1", "cid": 1001, "title": "第一集", "duration": 61, "page": 1, "aid": 11},
                {"bvid": "BV2", "cid": 1002, "title": "第二集", "duration": 62, "page": 1, "aid": 12},
                {"bvid": "BV3", "cid": 0, "title": "第三集", "duration": 63, "page": 2, "aid": 13},
            ],
            "count": 5,
            "hasMore": True,
        },
        2: {
            "items": [
                {"bvid": "BV4", "cid": 1004, "title": "第四集", "duration": 64, "page": 1, "aid": 14},
                {"bvid": "BV5", "cid": 1005, "title": "第五集", "duration": 65, "page": 1, "aid": 15},
            ],
            "count": 5,
            "hasMore": False,
        },
    }

    async def fake_season(client, mid, season_id, page=1):
        calls.append(("season", mid, season_id, page))
        return pages.get(page, {"items": [], "count": 5, "hasMore": False})

    async def fake_series(client, mid, series_id, page=1):
        calls.append(("series", mid, series_id, page))
        return pages.get(page, {"items": [], "count": 5, "hasMore": False})

    async def fake_fav(client, media_id, page=1):
        calls.append(("fav", 0, media_id, page))
        return pages.get(page, {"items": [], "count": 5, "hasMore": False})

    monkeypatch.setattr(playlist_service, "get_season", fake_season)
    monkeypatch.setattr(playlist_service, "get_series", fake_series)
    monkeypatch.setattr(playlist_service, "get_fav", fake_fav)
    return calls


@pytest.fixture()
def pages(monkeypatch):
    from app.bili import video as video_service

    requested: list[str] = []

    async def fake_get_pages(client, bvid):
        requested.append(bvid)
        return [
            {"cid": 1003, "page": 1, "part": "P1"},
            {"cid": 2003, "page": 2, "part": "P2"},
        ]

    monkeypatch.setattr(video_service, "get_pages", fake_get_pages)
    return requested


async def test_batch_limit_over_max_is_422(api: httpx.AsyncClient, asr, playlists):
    res = await api.post("/api/asr/batch", json={"kind": "season", "id": 42, "mid": 9, "limit": 51})
    assert res.status_code == 422
    assert asr.started == []


async def test_batch_limit_below_min_is_422(api: httpx.AsyncClient, asr, playlists):
    res = await api.post("/api/asr/batch", json={"kind": "season", "id": 42, "mid": 9, "limit": 0})
    assert res.status_code == 422
    assert asr.started == []


async def test_batch_rejects_unknown_kind(api: httpx.AsyncClient, asr, playlists):
    res = await api.post("/api/asr/batch", json={"kind": "channel", "id": 42, "mid": 9})
    assert res.status_code == 400
    assert "kind" in res.text
    assert asr.started == []


async def test_batch_requires_playlist_id(api: httpx.AsyncClient, asr, playlists):
    res = await api.post("/api/asr/batch", json={"kind": "season", "mid": 9})
    assert res.status_code == 400
    assert asr.started == []


async def test_batch_requires_mid_for_season(api: httpx.AsyncClient, asr, playlists):
    res = await api.post("/api/asr/batch", json={"kind": "season", "id": 42})
    assert res.status_code == 400
    assert "mid" in res.text
    assert asr.started == []


async def test_batch_rejected_when_asr_disabled(api: httpx.AsyncClient, app, playlists):
    app.state.asr = FakeAsr()
    app.state.settings = app.state.settings.model_copy(update={"asr_provider": "none"})
    res = await api.post("/api/asr/batch", json={"kind": "season", "id": 42, "mid": 9})
    assert res.status_code == 400
    assert "asr" in res.text


async def test_batch_empty_playlist_returns_zero(api: httpx.AsyncClient, asr, monkeypatch):
    from app.bili import playlist as playlist_service

    async def empty(client, mid, season_id, page=1):
        return {"items": [], "count": 0, "hasMore": False}

    monkeypatch.setattr(playlist_service, "get_season", empty)
    res = await api.post("/api/asr/batch", json={"kind": "season", "id": 42, "mid": 9})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["count"] == 0
    assert data["items"] == []
    assert asr.started == []


async def test_batch_creates_one_job_per_video(api: httpx.AsyncClient, asr, playlists, pages):
    res = await api.post(
        "/api/asr/batch",
        json={"kind": "season", "id": 42, "mid": 9, "limit": 3, "language": "zh", "translateTo": "en"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["count"] == 3
    assert data["total"] == 5
    assert data["truncated"] is True
    assert [item["bvid"] for item in data["items"]] == ["BV1", "BV2", "BV3"]
    assert [item["cid"] for item in data["items"]] == [1001, 1002, 2003]
    assert [item["title"] for item in data["items"]] == ["第一集", "第二集", "第三集"]
    assert [item["jobId"] for item in data["items"]] == ["job1", "job2", "job3"]
    assert all(item["status"] == "queued" for item in data["items"])

    assert len(asr.started) == 3
    first = asr.started[0]
    assert first["bvid"] == "BV1"
    assert first["cid"] == 1001
    assert first["title"] == "第一集"
    assert first["page"] == 1
    assert first["duration"] == 61
    assert first["language"] == "zh"
    assert first["translateTo"] == "en"
    assert first["bangumi"] is False
    assert pages == ["BV3"]


async def test_batch_payload_matches_single_job_contract(api: httpx.AsyncClient, asr, playlists, pages):
    from app.routers.asr_api import AsrJobPayload

    res = await api.post("/api/asr/batch", json={"kind": "season", "id": 42, "mid": 9, "limit": 2})
    assert res.status_code == 200, res.text
    payload = asr.started[0]
    assert set(payload).issubset(set(AsrJobPayload.model_fields))
    for key in ("bvid", "cid", "title", "page", "duration", "language", "translateTo", "summary", "model", "bangumi"):
        assert key in payload
    single = await api.post("/api/asr/jobs", json=payload)
    assert single.status_code == 200, single.text
    assert single.json()["kind"] == "asr"


async def test_batch_paginates_until_limit(api: httpx.AsyncClient, asr, playlists, pages):
    res = await api.post("/api/asr/batch", json={"kind": "season", "id": 42, "mid": 9, "limit": 4})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["count"] == 4
    assert [item["bvid"] for item in data["items"]] == ["BV1", "BV2", "BV3", "BV4"]
    assert [call[3] for call in playlists] == [1, 2]


async def test_batch_fav_needs_no_mid(api: httpx.AsyncClient, asr, playlists, pages):
    res = await api.post("/api/asr/batch", json={"kind": "fav", "id": 77, "limit": 2})
    assert res.status_code == 200, res.text
    assert res.json()["count"] == 2
    assert playlists[0][0] == "fav"


async def test_batch_series_uses_series_service(api: httpx.AsyncClient, asr, playlists, pages):
    res = await api.post("/api/asr/batch", json={"kind": "series", "id": 88, "mid": 5, "limit": 1})
    assert res.status_code == 200, res.text
    assert playlists[0][0] == "series"
    assert playlists[0][1] == 5
