from __future__ import annotations

import httpx
import pytest

from app.bili import sizes
from app.url_security import UnsafeUrl


class _Response:
    def __init__(self, status_code: int, headers: dict[str, str], url: str) -> None:
        self.status_code = status_code
        self.headers = headers
        self.url = url

    async def aclose(self) -> None:
        return None


class _Client:
    def __init__(self, responses: dict[str, _Response]) -> None:
        self.responses = responses
        self.requests: list[httpx.Request] = []

    def build_request(self, method: str, url: str, headers=None) -> httpx.Request:
        request = httpx.Request(method, url, headers=headers or {})
        # Simulate accidental credentials on a shared/custom client.  The probe
        # must remove these before sending the request.
        request.headers["Cookie"] = "SESSDATA=secret"
        request.headers["Origin"] = "https://www.bilibili.com"
        self.requests.append(request)
        return request

    async def send(self, request: httpx.Request, *, stream: bool) -> _Response:
        assert stream is True
        return self.responses[str(request.url)]


@pytest.mark.asyncio
async def test_probe_rejects_private_url_before_request(monkeypatch):
    calls: list[str] = []

    async def reject_private(url, *, allowed_hosts=None, **_kwargs):
        calls.append(url)
        raise UnsafeUrl("禁止访问本地或保留网络地址")

    monkeypatch.setattr(sizes, "validate_remote_url", reject_private)
    client = _Client({})
    with pytest.raises(UnsafeUrl, match="本地"):
        await sizes._probe_one(client, "http://127.0.0.1/video.mp4")

    assert calls == ["http://127.0.0.1/video.mp4"]
    assert client.requests == []


@pytest.mark.asyncio
async def test_probe_rejects_untrusted_redirect_before_request(monkeypatch):
    start = "https://upos-sz.bilivideo.com/start"
    evil = "https://attacker.example/video.mp4"
    calls: list[str] = []

    async def validate(url, *, allowed_hosts=None, **_kwargs):
        assert allowed_hosts == sizes.ALLOWED_MEDIA_HOSTS
        calls.append(url)
        if url == evil:
            raise UnsafeUrl("目标域名不在允许列表中")

    monkeypatch.setattr(sizes, "validate_remote_url", validate)
    client = _Client(
        {
            start: _Response(302, {"location": evil}, start),
        }
    )
    with pytest.raises(UnsafeUrl, match="允许列表"):
        await sizes._probe_one(client, start)

    assert calls == [start, evil]
    assert [str(request.url) for request in client.requests] == [start]
    assert "cookie" not in client.requests[0].headers
    assert "origin" not in client.requests[0].headers


@pytest.mark.asyncio
async def test_probe_allowlisted_host_reads_range_size_and_closes_response(monkeypatch):
    url = "https://upos-sz.bilivideo.com/video.mp4"
    calls: list[tuple[str, tuple[str, ...] | None]] = []

    async def validate(url, *, allowed_hosts=None, **_kwargs):
        calls.append((url, allowed_hosts))

    response = _Response(206, {"content-range": "bytes 0-1/123456"}, url)
    client = _Client({url: response})
    monkeypatch.setattr(sizes, "validate_remote_url", validate)

    result = await sizes._probe_one(client, url)

    assert result == 123456
    assert calls == [(url, sizes.ALLOWED_MEDIA_HOSTS)]
    assert client.requests[0].headers["Range"] == "bytes=0-1"
    assert "cookie" not in client.requests[0].headers
    assert "origin" not in client.requests[0].headers
