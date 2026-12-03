from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any

import httpx

from ..concurrency import loop_semaphore
from .errors import BiliError

CACHE_TTL = 1800.0
_CACHE: dict[str, tuple[float, int]] = {}
_SEMAPHORE = loop_semaphore(6)
_RANGE_RE = re.compile(r"bytes\s+\d+-\d+/(\d+)", re.I)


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


async def _probe_one(client: httpx.AsyncClient, url: str) -> int:
    async with _SEMAPHORE.get():
        try:
            resp = await client.get(url, headers={"Range": "bytes=0-1"})
        except (httpx.HTTPError, BiliError):
            return 0
        if resp.status_code not in (200, 206):
            return 0
        header = resp.headers.get("content-range") or ""
        match = _RANGE_RE.search(header)
        if match:
            return int(match.group(1))
        if resp.status_code == 200 and resp.headers.get("content-length"):
            return int(resp.headers["content-length"])
        return 0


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
        async with httpx.AsyncClient(headers=headers, timeout=timeout, follow_redirects=True) as client:
            results = await asyncio.gather(
                *(_probe_one(client, url) for url in wanted.values()), return_exceptions=True
            )
    except (httpx.HTTPError, BiliError):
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
