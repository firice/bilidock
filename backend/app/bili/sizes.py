from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any
from urllib.parse import urljoin

import httpx

from ..concurrency import loop_semaphore
from ..media_token import ALLOWED_MEDIA_HOSTS
from ..url_security import UnsafeUrl, resolve_public_host, validate_remote_url
from .client import _pinned_client
from .errors import BiliError

CACHE_TTL = 1800.0
_CACHE: dict[str, tuple[float, int]] = {}
_SEMAPHORE = loop_semaphore(6)
_RANGE_RE = re.compile(r"bytes\s+\d+-\d+/(\d+)", re.I)
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECTS = 3


def _cache_key(url: str) -> str:

    return url.split("?", 1)[0]


def cached_size(url: str) -> int:
    hit = _CACHE.get(_cache_key(url))
    if not hit:
        return 0
    stamp, size = hit
    if time.time() - stamp > CACHE_TTL:
        return 0
    return size


async def _probe_one(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_redirects: int = _MAX_REDIRECTS,
    timeout: float = 8.0,
) -> int:
    async with _SEMAPHORE.get():
        if max_redirects < 0:
            raise ValueError("max_redirects must be non-negative")
        max_redirects = min(int(max_redirects), _MAX_REDIRECTS)
        current = str(url).strip()
        redirects = 0
        while True:
            # Resolve each hop and use the verified address for the connection.
            pinned = isinstance(client, httpx.AsyncClient)
            if pinned:
                parts, ip = await resolve_public_host(current, allowed_hosts=ALLOWED_MEDIA_HOSTS)
                request_client = _pinned_client(parts, ip, timeout)
            else:
                await validate_remote_url(current, allowed_hosts=ALLOWED_MEDIA_HOSTS)
                request_client = client
            response: httpx.Response | None = None
            try:
                headers = dict(getattr(client, "headers", {}))
                headers["Range"] = "bytes=0-1"
                request = request_client.build_request("GET", current, headers=headers)
                # This helper is intentionally independent of the authenticated
                # BiliClient.  Keep it safe even if a custom client supplies a
                # cookie or browser origin header by accident.
                for key in list(request.headers):
                    if key.casefold() in {"cookie", "origin"}:
                        del request.headers[key]
                response = await request_client.send(request, stream=True)
                status = response.status_code
                if status in _REDIRECT_STATUS_CODES:
                    location = response.headers.get("location")
                    if not location:
                        raise UnsafeUrl("大小探测重定向缺少目标")
                    redirects += 1
                    if redirects > max_redirects:
                        raise UnsafeUrl("大小探测重定向次数过多")
                    current = urljoin(current, location)
                    continue
                if status not in (200, 206):
                    return 0
                header = response.headers.get("content-range") or ""
                match = _RANGE_RE.search(header)
                if match:
                    return int(match.group(1))
                if status == 200 and response.headers.get("content-length"):
                    try:
                        return int(response.headers["content-length"])
                    except ValueError:
                        return 0
                return 0
            except (httpx.HTTPError, BiliError):
                return 0
            finally:
                if response is not None:
                    await response.aclose()
                if pinned:
                    await request_client.aclose()


def _enabled() -> bool:
    flag = os.environ.get("BILIDOCK_SIZE_PROBE", "1").strip().lower()
    return flag not in ("0", "false", "off", "no")


async def probe(urls: list[str], *, timeout: float = 8.0) -> dict[str, int]:

    if not _enabled():
        return {}
    wanted: dict[str, str] = {}
    out: dict[str, int] = {}
    for url in urls:
        if not url:
            continue
        key = _cache_key(url)
        hit = cached_size(url)
        if hit:
            out[key] = hit
        else:
            wanted[key] = url
    if not wanted:
        return out
    headers = {
        "Referer": "https://www.bilibili.com/",
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.0 Safari/605.1.15"
        ),
    }
    try:
        async with httpx.AsyncClient(
            headers=headers,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            cookies={},
        ) as client:
            results = await asyncio.gather(
                *(_probe_one(client, url, timeout=timeout) for url in wanted.values()), return_exceptions=True
            )
    except httpx.HTTPError, BiliError:
        return out
    for key, size in zip(wanted, results, strict=False):
        if isinstance(size, int) and size > 0:
            _CACHE[key] = (time.time(), size)
            out[key] = size
    return out


def attach(streams: list[dict[str, Any]], sizes: dict[str, int]) -> None:

    for stream in streams:
        raw = stream.get("rawUrl") or ""
        exact = sizes.get(_cache_key(raw)) if raw else 0
        if exact:
            stream["size"] = exact
            stream["sizeExact"] = True
        else:
            stream.setdefault("sizeExact", False)
