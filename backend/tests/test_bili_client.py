from __future__ import annotations

import httpx

from app.bili.client import BiliClient
from app.config import Settings
from app.store import Store


async def test_get_json_accepts_top_level_array(tmp_path):
    settings = Settings(data_dir=tmp_path / "data", secret_key="unit-test-secret")
    settings.ensure_dirs()
    store = Store(settings.database_path)
    client = BiliClient(settings, store)
    client._defaults = {"buvid3": "test-buvid"}

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["videoID"] == "BV11Su86XEuP"
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json=[{"segment": [159.401, 168.97], "category": "sponsor"}],
            request=request,
        )

    await client._http.aclose()
    client._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        result = await client.get_json(
            "https://bsb.wuyuan.dev/api/skipSegments",
            params={"videoID": "BV11Su86XEuP"},
            what="标记服务",
        )
        assert result == [{"segment": [159.401, 168.97], "category": "sponsor"}]
    finally:
        await client.close()
