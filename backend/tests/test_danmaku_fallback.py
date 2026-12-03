from __future__ import annotations

import httpx

from app.bili import danmaku as danmaku_service

XML = (
    b'<?xml version="1.0" encoding="UTF-8"?><i><d p="2.00,1,25,16777215,1600000000,0,abc,1">'
    b"\xe5\xbc\xb9\xe5\xb9\x95</d></i>"
)


class _FlakyClient:
    def __init__(self) -> None:
        self.urls: list[str] = []

    async def fetch_bytes(self, url: str) -> bytes:
        self.urls.append(url)
        if "list.so" in url:
            raise httpx.HTTPStatusError(
                "412 Precondition Failed",
                request=httpx.Request("GET", url),
                response=httpx.Response(412, request=httpx.Request("GET", url)),
            )
        return XML


class _BothFailClient:
    async def fetch_bytes(self, url: str) -> bytes:
        raise httpx.HTTPStatusError(
            "412 Precondition Failed",
            request=httpx.Request("GET", url),
            response=httpx.Response(412, request=httpx.Request("GET", url)),
        )


def test_falls_back_to_cdn_when_api_is_blocked():
    danmaku_service._cache.clear()
    client = _FlakyClient()
    import asyncio

    items = asyncio.run(danmaku_service.get_danmaku(client, 999_000_001))
    assert [item["text"] for item in items] == ["弹幕"]
    assert any("list.so" in url for url in client.urls)
    assert any("comment.bilibili.com/999000001.xml" in url for url in client.urls)


def test_error_surfaces_when_both_sources_fail():
    danmaku_service._cache.clear()
    import asyncio

    try:
        asyncio.run(danmaku_service.get_danmaku(_BothFailClient(), 999_000_002))
    except httpx.HTTPStatusError as exc:
        assert exc.response.status_code == 412
    else:
        raise AssertionError("两个源都失败时应该抛错")
