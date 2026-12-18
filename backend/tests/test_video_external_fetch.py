from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.bili import video as video_service


class SubtitleClient:
    logged_in = True

    def __init__(self) -> None:
        self.settings = SimpleNamespace(secret_key="test-secret")
        self.fetches: list[tuple[str, str | None, float | None]] = []

    async def get_json(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "data": {
                "subtitle": {
                    "subtitles": [
                        {
                            "lan": "zh-CN",
                            "lan_doc": "中文（中国）",
                            "subtitle_url": "//upos-sz.bilivideo.com/subtitle.json",
                        }
                    ]
                }
            }
        }

    async def fetch_bytes(
        self, url: str, *, referer: str | None = None, timeout: float | None = None
    ) -> bytes:
        self.fetches.append((url, referer, timeout))
        return json.dumps(
            {"body": [{"from": 0, "to": 1.25, "content": "测试字幕"}]}
        ).encode()


@pytest.mark.asyncio
async def test_subtitles_fetch_raw_url_without_direct_external_client(settings, store):
    client = SubtitleClient()

    result = await video_service.get_subtitles(client, settings, store, "BV1test", 123, 456)

    assert result[0]["lan"] == "zh-CN"
    assert result[0]["url"] == "/api/video/BV1test/subtitle/zh-CN.srt"
    assert client.fetches == [
        ("https://upos-sz.bilivideo.com/subtitle.json", "https://www.bilibili.com/video/BV1test", None)
    ]
