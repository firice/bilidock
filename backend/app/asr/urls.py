from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlunsplit

from ..url_security import UnsafeUrl, split_safe_url, validate_remote_url, validate_remote_url_sync


def normalize_openai_base_url(value: str) -> str:
    """Normalize an OpenAI-compatible service root for /v1 endpoints."""

    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    try:
        parts = split_safe_url(text, allow_private=True)
    except UnsafeUrl:
        return ""
    # A bare host such as https://api.openai.com is the common shorthand.
    # Preserve non-root paths because gateways often expose /compatible-mode/v1
    # or /api/paas/v4 rather than the literal /v1 path.
    if parts.scheme and parts.netloc and parts.path in ("", "/"):
        return urlunsplit((parts.scheme, parts.netloc, "/v1", parts.query, ""))
    return text


def _validate_private_http_destination(parts) -> None:
    host = parts.hostname or ""
    try:
        literal = ipaddress.ip_address(host)
        addresses = [literal]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, parts.port or 80, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise UnsafeUrl("无法解析 OpenAI 兼容接口地址") from exc
        addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    if not addresses:
        raise UnsafeUrl("无法解析 OpenAI 兼容接口地址")
    for address in addresses:
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if address.is_reserved or address.is_multicast or address.is_unspecified or address.is_link_local:
            raise UnsafeUrl("非 HTTPS OpenAI 接口仅允许本地或私有网段地址")
        if not (address.is_private or address.is_loopback or address.is_link_local):
            raise UnsafeUrl("公网 OpenAI 兼容接口必须使用 HTTPS")


def validate_openai_base_url_sync(value: str | None, *, allow_private: bool = False) -> str:
    base = normalize_openai_base_url(value or "")
    if not base:
        raise UnsafeUrl("OpenAI 兼容接口地址无效")
    parts = validate_remote_url_sync(base, allow_private=allow_private)
    if parts.scheme != "https":
        if not allow_private:
            raise UnsafeUrl("OpenAI 兼容接口必须使用 HTTPS")
        _validate_private_http_destination(parts)
    return base


async def validate_openai_base_url(value: str | None, *, allow_private: bool = False) -> str:
    base = normalize_openai_base_url(value or "")
    if not base:
        raise UnsafeUrl("OpenAI 兼容接口地址无效")
    parts = await validate_remote_url(base, allow_private=allow_private)
    if parts.scheme != "https":
        if not allow_private:
            raise UnsafeUrl("OpenAI 兼容接口必须使用 HTTPS")
        try:
            await asyncio.wait_for(asyncio.to_thread(_validate_private_http_destination, parts), timeout=5.0)
        except TimeoutError as exc:
            raise UnsafeUrl("解析 OpenAI 兼容接口地址超时") from exc
    return base
