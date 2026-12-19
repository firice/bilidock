from __future__ import annotations

from typing import Any

import pytest

from app.bili import video as video_service
from app.bili.errors import UpstreamError
from app.config import Settings


class FakeClient:
    def __init__(self, routes: dict[str, Any], *, logged_in: bool = False):
        self.routes = routes
        self.logged_in = logged_in
        self.calls: list[dict[str, Any]] = []

    async def get_json(self, url: str, *, params: dict[str, Any] | None = None, **_kwargs: Any) -> dict[str, Any]:
        self.calls.append({"url": url, "params": dict(params or {})})
        for key, payload in self.routes.items():
            if key in url:
                if isinstance(payload, Exception):
                    raise payload
                return payload
        raise UpstreamError(f"未预置的 URL: {url}")


def html5_payload() -> dict[str, Any]:
    return {
        "code": 0,
        "data": {
            "quality": 64,
            "format": "mp4720",
            "accept_quality": [64, 32, 16],
            "accept_description": ["高清 720P", "清晰 480P", "流畅 360P"],
            "durl": [
                {
                    "order": 1,
                    "length": 213000,
                    "size": 415880138,
                    "url": "https://upos-sz.bilivideo.com/a.mp4?deadline=9999999999",
                    "backup_url": ["https://backup.bilivideo.com/a.mp4"],
                }
            ],
        },
    }


@pytest.fixture()
def settings(tmp_path) -> Settings:
    value = Settings(asr_provider="none", data_dir=str(tmp_path), secret_key="test-secret")
    value.ensure_dirs()
    return value


@pytest.mark.asyncio
async def test_get_progressive_uses_html5_durl(settings: Settings):
    client = FakeClient({video_service.PLAYURL_LEGACY_URL: html5_payload()})
    stream = await video_service.get_progressive(client, settings, "BV1Fx14zgEPn", 43965743808, qn=64)

    assert stream["format"] == "mp4720"
    assert stream["quality"] == 64
    assert stream["size"] == 415880138
    assert stream["source"] == "html5"
    assert stream["isPreview"] is False

    assert stream["url"].startswith("/media/bili?u=")

    call = client.calls[0]
    assert call["params"]["platform"] == "html5"
    assert call["params"]["fnval"] == 1
    assert call["params"]["cid"] == 43965743808


@pytest.mark.asyncio
async def test_get_progressive_retries_lower_quality(settings: Settings):
    empty = {"code": 0, "data": {"quality": 80, "durl": []}}
    client = FakeClient({video_service.PLAYURL_LEGACY_URL: empty})
    client.routes = {}

    responses = [empty, html5_payload()]

    async def fake_get_json(url: str, *, params: dict[str, Any] | None = None, **_kwargs: Any):
        client.calls.append({"url": url, "params": dict(params or {})})
        return responses[min(len(client.calls) - 1, len(responses) - 1)]

    client.get_json = fake_get_json
    stream = await video_service.get_progressive(client, settings, "BV1Fx14zgEPn", 43965743808, qn=80)
    assert stream["format"] == "mp4720"
    assert [c["params"]["qn"] for c in client.calls] == [80, video_service.HTML5_QUALITY]


@pytest.mark.asyncio
async def test_get_progressive_falls_back_to_pgc(settings: Settings):
    view = {
        "code": 0,
        "data": {
            "bvid": "BV1Fx14zgEPn",
            "cid": 43965743808,
            "redirect_url": "https://www.bilibili.com/bangumi/play/ep1234567",
        },
    }
    pgc = {
        "code": 0,
        "result": {
            "video_info": {
                "quality": 64,
                "format": "mp4720",
                "durl": [{"url": "https://upos-sz.bilivideo.com/ep.mp4", "size": 1024, "length": 60000}],
            }
        },
    }
    client = FakeClient(
        {
            video_service.PLAYURL_LEGACY_URL: {"code": 0, "data": {"durl": []}},
            video_service.VIEW_URL: view,
            video_service.PGC_PLAYURL_URL: pgc,
        }
    )
    stream = await video_service.get_progressive(client, settings, "BV1Fx14zgEPn", 43965743808)
    assert stream["source"] == "pgc"
    assert stream["isPreview"] is False
    assert stream["url"].startswith("/media/bili?u=")


@pytest.mark.asyncio
async def test_get_progressive_raises_when_nothing_available(settings: Settings):
    client = FakeClient(
        {
            video_service.PLAYURL_LEGACY_URL: {"code": 0, "data": {"durl": []}},
            video_service.VIEW_URL: {"code": -404, "message": "啥都木有"},
        }
    )
    with pytest.raises(UpstreamError):
        await video_service.get_progressive(client, settings, "BV1Fx14zgEPn", 43965743808)
