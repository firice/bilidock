from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
import zlib
from typing import Any

from ..concurrency import loop_lock
from .client import BiliClient

DANMAKU_URL = "https://api.bilibili.com/x/v1/dm/list.so"
CDN_DANMAKU_URL = "https://comment.bilibili.com"
_cache: dict[int, tuple[float, list[dict[str, Any]]]] = {}

_lock = loop_lock()
_CACHE_TTL = 900
_MAX_ITEMS = 8000


def _decompress(data: bytes) -> bytes:
    for wbits in (-15, 15, 47):
        try:
            return zlib.decompress(data, wbits)
        except zlib.error:
            continue
    return data


def parse_danmaku_xml(xml_text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not xml_text or "<d " not in xml_text:
        return items
    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
    except ET.ParseError:
        for match in re.finditer(r'<d p="([^"]*)"[^>]*>(.*?)</d>', xml_text, re.S):
            attrs, text = match.group(1), match.group(2)
            item = _make_item(attrs, text)
            if item:
                items.append(item)
        return items
    for node in root.iter("d"):
        item = _make_item(node.attrib.get("p", ""), node.text or "")
        if item:
            items.append(item)
    return items


def _make_item(p: str, text: str) -> dict[str, Any] | None:
    try:
        parts = p.split(",")
        if len(parts) < 8:
            return None
        mode = int(parts[1])
        color = int(parts[3])
        size = int(parts[2])
        t = float(parts[0])
    except (ValueError, IndexError):
        return None
    if mode not in (1, 2, 3, 4, 5, 6):
        return None
    text = text.strip()
    if not text:
        return None
    return {
        "t": round(t, 2),
        "mode": 5 if mode == 5 else (4 if mode == 4 else 1),
        "size": size,
        "color": color,
        "text": text,
    }


async def _fetch_raw(client: BiliClient, cid: int) -> bytes:

    try:
        return await client.fetch_bytes(f"{DANMAKU_URL}?oid={cid}")
    except Exception as exc:
        fallback = await client.fetch_bytes(f"{CDN_DANMAKU_URL}/{cid}.xml")
        if not fallback:
            raise exc
        return fallback


async def get_danmaku(client: BiliClient, cid: int) -> list[dict[str, Any]]:
    now = time.time()
    cached = _cache.get(cid)
    if cached and now - cached[0] < _CACHE_TTL:
        return cached[1]
    async with _lock.get():
        cached = _cache.get(cid)
        if cached and now - cached[0] < _CACHE_TTL:
            return cached[1]
        raw = await _fetch_raw(client, cid)
        data = _decompress(raw)
        text = data.decode("utf-8", errors="replace")
        items = parse_danmaku_xml(text)
        if len(items) > _MAX_ITEMS:
            items = items[:_MAX_ITEMS]
        items.sort(key=lambda x: x["t"])
        _cache[cid] = (now, items)
        if len(_cache) > 60:
            oldest = min(_cache, key=lambda k: _cache[k][0])
            _cache.pop(oldest, None)
        return items
