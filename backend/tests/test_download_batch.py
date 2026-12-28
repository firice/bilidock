from __future__ import annotations

import httpx
import pytest

from app.routers.download_api import _trim


def _page(ids: list[str], *, total: int, has_more: bool) -> dict:
    return {
        "items": [{"bvid": bvid, "cid": 1000 + index, "title": f"第 {bvid} 集"} for index, bvid in enumerate(ids)],
        "count": total,
        "hasMore": has_more,
    }


@pytest.fixture()
def queued(monkeypatch, app):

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
    return started


@pytest.fixture()
def playlist_calls(monkeypatch):
    calls: list[int] = []
    pages = {
        1: _page(["BV1", "BV2", "BV3"], total=7, has_more=True),
        2: _page(["BV4", "BV5", "BV6"], total=7, has_more=True),
        3: _page(["BV7"], total=7, has_more=False),
    }

    async def fake_season(client, mid, season_id, page=1):
        calls.append(page)
        return pages.get(page, {"items": [], "count": 7, "hasMore": False})

    from app.bili import playlist as playlist_service

    monkeypatch.setattr(playlist_service, "get_season", fake_season)
    return calls


async def test_batch_download_pages_until_limit(api: httpx.AsyncClient, playlist_calls, queued):
    res = await api.post(
        "/api/download/batch",
        json={"kind": "season", "id": 42, "mid": 9, "type": "audio", "limit": 5},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["count"] == 5
    assert [item["bvid"] for item in queued] == ["BV1", "BV2", "BV3", "BV4", "BV5"]
    assert data["total"] == 7
    assert data["truncated"] is True
    assert [job["payload"]["bvid"] for job in data["jobs"]] == ["BV1", "BV2", "BV3", "BV4", "BV5"]

    assert playlist_calls == [1, 2]


async def test_batch_download_pages_until_end(api: httpx.AsyncClient, playlist_calls, queued):
    res = await api.post(
        "/api/download/batch",
        json={"kind": "season", "id": 42, "mid": 9, "type": "audio", "limit": 200},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["count"] == 7
    assert data["total"] == 7
    assert data["truncated"] is False
    assert playlist_calls == [1, 2, 3]


async def test_batch_download_unknown_kind_rejected(api: httpx.AsyncClient):
    res = await api.post("/api/download/batch", json={"kind": "channel", "id": 1})
    assert res.status_code == 400
    assert "kind" in res.text


async def test_batch_download_explicit_items_preserve_episode_and_page(api: httpx.AsyncClient, queued):
    res = await api.post(
        "/api/download/batch",
        json={
            "items": [{"bvid": "BV1", "cid": 101, "page": 2, "ep": 733316}, {"bvid": "BV2", "cid": 202}],
            "type": "audio",
        },
    )
    assert res.status_code == 200, res.text
    assert queued[0]["page"] == 2
    assert queued[0]["ep"] == 733316


async def test_batch_download_explicit_items_still_work(api: httpx.AsyncClient, queued):
    res = await api.post(
        "/api/download/batch",
        json={"items": [{"bvid": "BV1", "cid": 1}, {"bvid": "BV2", "cid": 2}], "type": "audio"},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["count"] == 2
    assert data["total"] == 2
    assert data["truncated"] is False


async def test_batch_download_empty_playlist_returns_400(api: httpx.AsyncClient, monkeypatch):
    from app.bili import playlist as playlist_service

    async def empty(client, mid, season_id, page=1):
        return {"items": [], "count": 0, "hasMore": False}

    monkeypatch.setattr(playlist_service, "get_season", empty)
    res = await api.post("/api/download/batch", json={"kind": "season", "id": 1, "mid": 2})
    assert res.status_code == 400


async def test_download_job_endpoints_reject_asr_job(api: httpx.AsyncClient, app):
    app.state.store.create_job({"id": "asr-job", "kind": "asr", "status": "queued", "payload": {}})
    cancel = await api.post("/api/download/jobs/asr-job/cancel")
    remove = await api.delete("/api/download/jobs/asr-job")
    assert cancel.status_code == 404
    assert remove.status_code == 404
    assert app.state.store.get_job("asr-job") is not None


def test_trim_maps_byte_progress_from_legacy_message():
    item = _trim(
        {
            "id": "job",
            "kind": "download",
            "status": "running",
            "stage": "下载中",
            "message": "12MB / 24MB · 3.0MB/s",
            "progress": 0.42,
            "payload": {},
            "result": {},
        }
    )

    assert item["progress"] == 0.42
    assert item["downloadedBytes"] == 12 * 1024 * 1024
    assert item["totalBytes"] == 24 * 1024 * 1024
    assert item["speedBytesPerSecond"] == 3 * 1024 * 1024
    assert item["mediaProgress"] is None
    assert item["stage"] == "下载中"


def test_trim_maps_media_progress_and_keeps_unknown_bytes_null():
    item = _trim(
        {
            "id": "job",
            "kind": "download",
            "status": "running",
            "message": "已下载 12s / 24s",
            "progress": 0.5,
            "payload": {},
            "result": {},
        }
    )

    assert item["downloadedBytes"] is None
    assert item["totalBytes"] is None
    assert item["speedBytesPerSecond"] is None
    assert item["mediaProgress"] == 0.5


def test_trim_uses_completed_result_size_without_inventing_running_bytes():
    running = _trim(
        {
            "id": "running",
            "kind": "download",
            "status": "running",
            "progress": 0.8,
            "payload": {},
            "result": {"size": 1234},
        }
    )
    done = _trim(
        {
            "id": "done",
            "kind": "download",
            "status": "done",
            "progress": 1.0,
            "payload": {},
            "result": {"size": 1234},
        }
    )

    assert running["downloadedBytes"] is None
    assert running["totalBytes"] is None
    assert done["downloadedBytes"] == 1234
    assert done["totalBytes"] == 1234
