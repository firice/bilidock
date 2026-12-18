from __future__ import annotations

import socket

import pytest

from app.url_security import UnsafeUrl, resolve_public_host_sync, split_safe_url


def test_split_safe_url_rejects_credentials_controls_and_allowlist_suffix():
    with pytest.raises(UnsafeUrl):
        split_safe_url("https://user:pass@example.com/file")
    with pytest.raises(UnsafeUrl):
        split_safe_url("https://example.com/line\nfeed")
    with pytest.raises(UnsafeUrl):
        split_safe_url("https://evilbilivideo.com/file", allowed_hosts=("bilivideo.com",))


def test_split_safe_url_matches_idna_allowlist():
    parts = split_safe_url(
        "https://BÜCHER.Example./file",
        allowed_hosts=("xn--bcher-kva.example",),
    )
    assert parts.hostname == "bücher.example."


def test_resolve_public_host_pins_one_public_address_and_rejects_private(monkeypatch):
    def public(*_args, **_kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", public)
    parts, ip = resolve_public_host_sync("https://cdn.example/file")
    assert parts.hostname == "cdn.example"
    assert ip == "93.184.216.34"

    def mixed(*_args, **_kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", mixed)
    with pytest.raises(UnsafeUrl, match="本地"):
        resolve_public_host_sync("https://cdn.example/file")
