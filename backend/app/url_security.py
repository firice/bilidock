from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import SplitResult, urljoin, urlsplit


class UnsafeUrl(ValueError):
    """Raised when an outbound URL is not safe for server-side fetching."""


def _host_is_allowed(host: str, allowed_hosts: tuple[str, ...] | None) -> bool:
    if not allowed_hosts:
        return True
    try:
        canonical = host.encode("idna").decode("ascii").lower().rstrip(".")
        allowed = tuple(
            item.encode("idna").decode("ascii").lower().rstrip(".")
            for item in allowed_hosts
        )
    except UnicodeError as exc:
        raise UnsafeUrl("目标域名无效") from exc
    return any(canonical == item or canonical.endswith("." + item) for item in allowed)


def _reject_ip(address: str) -> None:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError as exc:
        raise UnsafeUrl("目标地址不是有效 IP") from exc
    # is_global excludes loopback, link-local, private, multicast, unspecified,
    # documentation and other special ranges. Handle IPv4-mapped IPv6 explicitly.
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if not ip.is_global:
        raise UnsafeUrl("禁止访问本地或保留网络地址")


def split_safe_url(
    value: str,
    *,
    allowed_hosts: tuple[str, ...] | None = None,
    allow_private: bool = False,
) -> SplitResult:
    text = str(value or "").strip()
    if len(text) > 4096:
        raise UnsafeUrl("URL 过长")
    if any(ord(char) < 0x20 or ord(char) == 0x7F or char.isspace() for char in text):
        raise UnsafeUrl("URL 含有非法空白字符")
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").rstrip(".").lower()
        port = parts.port
    except ValueError as exc:
        raise UnsafeUrl("URL 无效") from exc
    if parts.scheme not in {"http", "https"} or not parts.netloc or not host:
        raise UnsafeUrl("只允许 HTTP(S) URL")
    if parts.username is not None or parts.password is not None:
        raise UnsafeUrl("URL 不得包含用户凭据")
    if port is not None and not 1 <= port <= 65535:
        raise UnsafeUrl("URL 端口无效")
    if not _host_is_allowed(host, allowed_hosts):
        raise UnsafeUrl("目标域名不在允许列表中")
    if not allow_private:
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if literal is not None:
            _reject_ip(host)
    return parts


def resolve_public_host_sync(
    value: str,
    *,
    allowed_hosts: tuple[str, ...] | None = None,
) -> tuple[SplitResult, str]:
    """Validate a URL and return one verified public address to pin."""
    parts = split_safe_url(value, allowed_hosts=allowed_hosts, allow_private=True)
    host = parts.hostname or ""
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(
                host,
                parts.port or (443 if parts.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except OSError as exc:
            raise UnsafeUrl("无法解析目标域名") from exc
        addresses: list[str] = []
        for info in infos:
            address = str(info[4][0])
            if address not in addresses:
                addresses.append(address)
        if not addresses:
            raise UnsafeUrl("无法解析目标域名")
        for address in addresses:
            _reject_ip(address)
        return parts, addresses[0]
    _reject_ip(str(literal))
    return parts, str(literal)


async def resolve_public_host(
    value: str,
    *,
    allowed_hosts: tuple[str, ...] | None = None,
    timeout: float = 5.0,
) -> tuple[SplitResult, str]:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(resolve_public_host_sync, value, allowed_hosts=allowed_hosts),
            timeout=max(0.1, float(timeout)),
        )
    except TimeoutError as exc:
        raise UnsafeUrl("解析目标域名超时") from exc


def validate_remote_url_sync(
    value: str,
    *,
    allowed_hosts: tuple[str, ...] | None = None,
    allow_private: bool = False,
) -> SplitResult:
    parts = split_safe_url(value, allowed_hosts=allowed_hosts, allow_private=allow_private)
    if allow_private:
        return parts
    host = parts.hostname or ""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(
                host,
                parts.port or (443 if parts.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except OSError as exc:
            raise UnsafeUrl("无法解析目标域名") from exc
        if not infos:
            raise UnsafeUrl("无法解析目标域名")
        for info in infos:
            _reject_ip(info[4][0])
    return parts


async def validate_remote_url(
    value: str,
    *,
    allowed_hosts: tuple[str, ...] | None = None,
    allow_private: bool = False,
) -> SplitResult:
    parts = split_safe_url(value, allowed_hosts=allowed_hosts, allow_private=allow_private)
    if allow_private:
        return parts
    host = parts.hostname or ""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = await asyncio.to_thread(
                socket.getaddrinfo,
                host,
                parts.port or (443 if parts.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except OSError as exc:
            raise UnsafeUrl("无法解析目标域名") from exc
        if not infos:
            raise UnsafeUrl("无法解析目标域名")
        for info in infos:
            _reject_ip(info[4][0])
    return parts


async def validate_redirect(
    current: str,
    location: str,
    *,
    allowed_hosts: tuple[str, ...] | None = None,
    allow_private: bool = False,
) -> str:
    target = urljoin(current, location)
    await validate_remote_url(target, allowed_hosts=allowed_hosts, allow_private=allow_private)
    return target
