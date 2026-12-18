from __future__ import annotations

from typing import Any

import pytest

from app import linkhandler
from app.url_security import UnsafeUrl


class _RedirectClient:
    def __init__(self, locations: dict[str, str]) -> None:
        self.locations = locations
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    async def get_external_redirect(
        self, url: str, *, allowed_hosts: tuple[str, ...], **_kwargs: Any
    ) -> tuple[int, str | None]:
        self.calls.append((url, allowed_hosts))
        return 302, self.locations.get(url)


@pytest.mark.asyncio
async def test_shortlink_resolve_validates_redirect_and_parses_target(monkeypatch):
    source = "https://b23.tv/abc"
    target = "https://www.bilibili.com/video/BV1xx411c7mD"
    client = _RedirectClient({source: target})
    validated: list[tuple[str, str, tuple[str, ...] | None]] = []

    async def validate(current: str, location: str, *, allowed_hosts=None, **_kwargs):
        validated.append((current, location, allowed_hosts))
        return location

    monkeypatch.setattr(linkhandler, "validate_redirect", validate)
    result = await linkhandler.resolve(client, source)

    assert result["type"] == "video"
    assert result["bvid"] == "BV1xx411c7mD"
    assert client.calls == [(source, linkhandler.SHORTLINK_SOURCE_HOSTS)]
    assert validated == [(source, target, linkhandler.SHORTLINK_HOSTS)]


@pytest.mark.asyncio
async def test_shortlink_resolve_rejects_unsafe_target(monkeypatch):
    source = "https://b23.tv/abc"
    evil = "http://127.0.0.1:8000/private"
    client = _RedirectClient({source: evil})

    async def reject(*_args, **_kwargs):
        raise UnsafeUrl("目标域名不在允许列表中")

    monkeypatch.setattr(linkhandler, "validate_redirect", reject)
    with pytest.raises(ValueError, match="重定向地址不安全"):
        await linkhandler.resolve(client, source)
