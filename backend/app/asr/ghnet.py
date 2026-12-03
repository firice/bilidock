from __future__ import annotations

import ipaddress
import socket
import ssl
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from urllib.parse import urlsplit

import httpx

__all__ = [
    "DOH_ENDPOINTS",
    "DOT_SERVERS",
    "PLAIN_DNS_SERVERS",
    "GitHubIPTransport",
    "resolve_host_ips",
    "verify_ip",
]


PLAIN_DNS_SERVERS: tuple[tuple[str, str], ...] = (
    ("阿里公共 DNS", "223.5.5.5"),
    ("阿里公共 DNS 备用", "223.6.6.6"),
    ("腾讯 DNSPod", "119.29.29.29"),
    ("百度 DNS", "180.76.76.76"),
    ("114 DNS", "114.114.114.114"),
    ("114 DNS 备用", "114.114.115.115"),
    ("CNNIC DNS", "210.2.4.8"),
    ("OneDNS", "117.50.11.11"),
    ("Cloudflare", "1.0.0.1"),
    ("Quad9", "9.9.9.9"),
    ("OpenDNS", "208.67.222.222"),
)


DOH_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("阿里 DoH", "https://dns.alidns.com/resolve?name={host}&type=A"),
    ("腾讯 DoH", "https://doh.pub/resolve?name={host}&type=A"),
    ("阿里 DoH(IP)", "https://223.5.5.5/resolve?name={host}&type=A"),
)


DOT_SERVERS: tuple[tuple[str, str], ...] = (
    ("阿里 DoT", "223.5.5.5"),
    ("腾讯 DoT", "1.12.12.12"),
)

_DNS_TIMEOUT = 3.0
_TLS_TIMEOUT = 6.0
_MAX_IPS = 24


def _is_ipv4(text: str) -> bool:
    try:
        return isinstance(ipaddress.ip_address(text), ipaddress.IPv4Address)
    except ValueError:
        return False


def ssl_context() -> ssl.SSLContext:

    context = ssl.create_default_context()
    try:
        import certifi

        context.load_verify_locations(cafile=certifi.where())
        return context
    except Exception:
        return context


def _build_query(host: str, qid: bytes = b"\x12\x34") -> bytes:

    question = b"".join(bytes([len(part)]) + part.encode("idna") for part in host.split(".")) + b"\x00"
    header = qid + b"\x01\x00" + b"\x00\01" + b"\x00\x00" + b"\x00\x00" + b"\x00\x00"
    return header + question + b"\x00\x01\x00\x01"


def _parse_a_records(payload: bytes) -> list[str]:

    if len(payload) < 12:
        return []
    qdcount, ancount = struct.unpack(">HH", payload[4:8])
    offset = 12
    for _ in range(qdcount):
        while offset < len(payload) and payload[offset] != 0:
            offset += payload[offset] + 1
        offset += 5
    ips: list[str] = []
    for _ in range(ancount):
        if offset >= len(payload):
            break
        if payload[offset] & 0xC0 == 0xC0:
            offset += 2
        else:
            while offset < len(payload) and payload[offset] != 0:
                offset += payload[offset] + 1
            offset += 1
        if offset + 10 > len(payload):
            break
        rtype, _rdclass, _ttl, rdlength = struct.unpack(">HHIH", payload[offset : offset + 10])
        offset += 10
        rdata = payload[offset : offset + rdlength]
        offset += rdlength
        if rtype == 1 and rdlength == 4:
            ips.append(".".join(str(part) for part in rdata))
    return ips


def _query_plain_dns(host: str, server: str, timeout: float = _DNS_TIMEOUT) -> list[str]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        sock.sendto(_build_query(host), (server, 53))
        payload, _addr = sock.recvfrom(2048)
        return _parse_a_records(payload)
    except (TimeoutError, OSError):
        return []
    finally:
        sock.close()


def _query_dot(host: str, server: str, timeout: float = _DNS_TIMEOUT) -> list[str]:
    context = ssl_context()
    try:
        with (
            socket.create_connection((server, 853), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname="dns.alidns.com") as tls,
        ):
            message = _build_query(host)
            tls.sendall(struct.pack(">H", len(message)) + message)
            header = tls.recv(2)
            if len(header) < 2:
                return []
            length = struct.unpack(">H", header)[0]
            chunks: list[bytes] = []
            remaining = length
            while remaining > 0:
                chunk = tls.recv(min(remaining, 4096))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            return _parse_a_records(b"".join(chunks))
    except (TimeoutError, OSError, ssl.SSLError):
        return []


def _query_doh(host: str, endpoint: str, timeout: float = _DNS_TIMEOUT) -> list[str]:
    url = endpoint.format(host=host)
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            response = client.get(url, headers={"accept": "application/dns-json"})
        if response.status_code != 200:
            return []
        data = response.json()
    except Exception:
        return []
    ips: list[str] = []
    for answer in data.get("Answer") or []:
        if answer.get("type") == 1 and _is_ipv4(str(answer.get("data") or "")):
            ips.append(str(answer["data"]))
    return ips


def _system_ips(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return []
    ips: list[str] = []
    for info in infos:
        address = info[4][0]
        if _is_ipv4(address) and address not in ips:
            ips.append(address)
    return ips


def _collect(host: str, timeout: float) -> list[str]:

    found: list[str] = []
    with ThreadPoolExecutor(max_workers=16) as pool:
        jobs = [pool.submit(_system_ips, host)]
        for _name, server in PLAIN_DNS_SERVERS:
            jobs.append(pool.submit(_query_plain_dns, host, server, timeout))
        for _name, endpoint in DOH_ENDPOINTS:
            jobs.append(pool.submit(_query_doh, host, endpoint, timeout))
        for _name, server in DOT_SERVERS:
            jobs.append(pool.submit(_query_dot, host, server, timeout))
        for job in jobs:
            try:
                found.extend(job.result(timeout=timeout + 2))
            except (FutureTimeout, OSError, Exception):
                continue
    ordered: list[str] = []
    for ip in found:
        if _is_ipv4(ip) and ip not in ordered:
            ordered.append(ip)
    return ordered[:_MAX_IPS]


def resolve_host_ips(host: str, *, timeout: float = _DNS_TIMEOUT, limit: int = _MAX_IPS) -> list[str]:

    host = (host or "").strip()
    if not host:
        return []
    try:
        ips = _collect(host, timeout)
    except Exception:
        ips = []
    return ips[:limit]


def verify_ip(ip: str, sni: str, *, timeout: float = _TLS_TIMEOUT) -> tuple[bool, float]:

    context = ssl_context()
    started = time.monotonic()
    try:
        with (
            socket.create_connection((ip, 443), timeout=timeout) as raw,
            context.wrap_socket(raw, server_hostname=sni) as tls,
        ):
            tls.getpeercert()
            return True, time.monotonic() - started
    except (OSError, ssl.SSLError, ValueError):
        return False, time.monotonic() - started


def direct_targets(url: str, *, timeout: float = _DNS_TIMEOUT, limit: int = 8) -> list[tuple[str, str]]:

    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return []
    host = parts.hostname
    pool = resolve_host_ips(host, timeout=timeout, limit=limit)
    targets: list[tuple[str, str]] = []
    for ip in pool:
        netloc = f"{ip}:443" if parts.port else ip
        targets.append((parts._replace(netloc=netloc).geturl(), host))
    return targets


def is_github_like(host: str) -> bool:

    host = (host or "").lower()
    return (
        host == "github.com"
        or host.endswith(".github.com")
        or host.endswith(".githubusercontent.com")
        or host == "github.io"
        or host.endswith(".github.io")
        or host == "cdn.jsdelivr.net"
        or host == "fastly.jsdelivr.net"
        or host == "gcore.jsdelivr.net"
        or host == "huggingface.co"
        or host.endswith(".huggingface.co")
        or host == "hf-mirror.com"
    )


class GitHubIPTransport(httpx.HTTPTransport):
    def __init__(self, *args, hosts: tuple[str, ...] | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._hosts = tuple(hosts) if hosts else None
        self._pools: dict[str, list[str]] = {}

    def _eligible(self, host: str) -> bool:
        if self._hosts is not None:
            return host in self._hosts
        return is_github_like(host)

    def _pool_for(self, host: str) -> list[str]:
        cached = self._pools.get(host)
        if cached:
            return cached
        pool = resolve_host_ips(host, limit=12)
        self._pools[host] = pool
        return pool

    def handle_request(self, request: httpx.Request) -> httpx.Response:

        host = request.url.host
        if request.url.scheme != "https" or not self._eligible(host):
            return super().handle_request(request)

        pool = self._pool_for(host)
        if not pool:
            return super().handle_request(request)

        if request.method in ("GET", "HEAD"):
            content = b""
        else:
            try:
                content = request.read()
            except Exception:
                content = b""
        last_error: Exception | None = None
        for ip in pool:
            url = request.url.copy_with(host=ip, port=request.url.port or 443)
            headers = httpx.Headers(request.headers)
            headers["Host"] = host
            new_request = httpx.Request(
                method=request.method,
                url=url,
                headers=headers,
                content=content,
                extensions={**request.extensions, "sni_hostname": host},
            )
            try:
                return super().handle_request(new_request)
            except Exception as exc:
                last_error = exc
                continue
        if last_error is not None:
            raise last_error
        return super().handle_request(request)
