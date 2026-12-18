from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest

import app.bili.client as client_module
from app.bili.client import BiliClient


class _Response:
    def __init__(self, request: httpx.Request, status: int, headers: dict[str, str], body: bytes = b"") -> None:
        self.request = request
        self.url = request.url
        self.status_code = status
        self.headers = httpx.Headers(headers)
        self._body = body
        self.closed = False

    async def aiter_bytes(self, _chunk_size: int):
        yield self._body

    async def aclose(self) -> None:
        self.closed = True


class _External:
    def __init__(self, response: _Response | None = None) -> None:
        self.response = response
        self.request: httpx.Request | None = None
        self.closed = False

    async def __aenter__(self) -> _External:
        return self

    async def __aexit__(self, *_args) -> None:
        self.closed = True

    def build_request(self, method: str, url: str, *, params=None, headers=None) -> httpx.Request:
        request = httpx.Request(method, url, params=params, headers=headers)
        self.request = request
        if self.response is not None:
            self.response.request = request
            self.response.url = request.url
        return request

    async def send(self, _request: httpx.Request, *, stream: bool) -> _Response:
        assert stream is True
        assert self.response is not None
        return self.response


def _client() -> BiliClient:
    client = object.__new__(BiliClient)
    client._ua = "test-agent"
    client.settings = SimpleNamespace(request_timeout=3.0)
    return client


@pytest.mark.asyncio
async def test_external_json_uses_fresh_no_credential_request(monkeypatch):
    client = _client()
    response = _Response(
        httpx.Request("GET", "https://sponsor.ajay.app/api"),
        200,
        {"set-cookie": "evil=1"},
        b'{"ok": true}',
    )
    external = _External(response)

    async def resolve(url, *, allowed_hosts=None, **_kwargs):
        assert allowed_hosts is None
        return urlsplit(url), "93.184.216.34"

    monkeypatch.setattr(client_module, "resolve_public_host", resolve)
    monkeypatch.setattr(client_module, "_pinned_client", lambda *_args, **_kwargs: external)

    result = await client.get_external_json("https://sponsor.ajay.app/api", what="SponsorBlock")

    assert result == {"ok": True}
    assert external.request is not None
    assert external.request.headers.get("user-agent") == "test-agent"
    assert external.request.headers.get("cookie") is None
    assert external.request.headers.get("origin") is None
    assert external.request.headers.get("authorization") is None
    assert response.closed is True
    assert external.closed is True


@pytest.mark.asyncio
async def test_external_redirect_returns_first_3xx_location(monkeypatch):
    client = _client()
    start = "https://b23.tv/abc"
    target = "https://www.bilibili.com/video/BV1xx411c7mD"
    response = _Response(
        httpx.Request("GET", start),
        302,
        {"location": target},
    )
    external = _External(response)
    resolved: list[tuple[str, tuple[str, ...] | None]] = []

    async def resolve(url, *, allowed_hosts=None, **_kwargs):
        resolved.append((url, allowed_hosts))
        return urlsplit(url), "93.184.216.34"

    monkeypatch.setattr(client_module, "resolve_public_host", resolve)
    monkeypatch.setattr(client_module, "_pinned_client", lambda *_args, **_kwargs: external)

    status, location = await client.get_external_redirect(start, allowed_hosts=("b23.tv",))

    assert (status, location) == (302, target)
    assert resolved == [(start, ("b23.tv",))]
    assert response.closed is True
    assert external.closed is True

@pytest.mark.asyncio
async def test_open_media_pinned_owns_and_closes_fresh_client(monkeypatch):
    client = _client()
    response = _Response(
        httpx.Request("GET", "https://upos-sz.bilivideo.com/video.m4s"),
        206,
        {"content-type": "video/mp4"},
        b"media",
    )
    external = _External(response)

    async def resolve(url, *, allowed_hosts=None, **_kwargs):
        assert allowed_hosts == client_module.ALLOWED_MEDIA_HOSTS
        return urlsplit(url), "93.184.216.34"

    monkeypatch.setattr(client_module, "resolve_public_host", resolve)
    monkeypatch.setattr(client_module, "_pinned_client", lambda *_args, **_kwargs: external)

    owned = await client.open_media_pinned(
        "https://upos-sz.bilivideo.com/video.m4s", "bytes=0-1"
    )
    assert external.request is not None
    assert external.request.headers["range"] == "bytes=0-1"
    assert external.request.headers.get("cookie") is None
    assert response.closed is False

    await owned.aclose()
    assert response.closed is True
    assert external.closed is True
    await owned.aclose()


@pytest.mark.asyncio
async def test_pinned_transport_accepts_httpcore_keyword_host(monkeypatch):
    transport = client_module._PinnedAsyncTransport("cdn.example", "93.184.216.34")
    backend = transport._pool._network_backend
    seen = {}

    async def fake_connect(host, port, timeout=None, local_address=None, socket_options=None):
        seen.update(
            host=host,
            port=port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )
        return object()

    monkeypatch.setattr(backend._backend, "connect_tcp", fake_connect)
    await backend.connect_tcp(host="cdn.example", port=443)
    await transport.aclose()

    assert seen["host"] == "93.184.216.34"
    assert seen["port"] == 443
