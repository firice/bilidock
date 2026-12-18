from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from .bili.client import BiliClient, av2bv
from .url_security import UnsafeUrl, validate_redirect

BV_RE = re.compile(r"^BV[0-9A-Za-z]{10}$")
PATH_BV_RE = re.compile(r"^/video/(BV[0-9A-Za-z]{10})(?:/|$)", re.I)
PATH_AV_RE = re.compile(r"^/video/av(\d+)(?:/|$)", re.I)
SS_RE = re.compile(r"^/bangumi/play/(ss\d+)(?:/|$)", re.I)
EP_RE = re.compile(r"^/bangumi/play/(ep\d+)(?:/|$)", re.I)
SPACE_RE = re.compile(r"^/(\d+)(?:/|$)")
LIVE_RE = re.compile(r"^/(?:h5/)?(\d+)(?:/|$)")
MEDIALIST_RE = re.compile(r"^/medialist/(?:play|detail)/")
PAGE_HOSTS = {"www.bilibili.com", "bilibili.com", "m.bilibili.com", "www.bilibili.tv", "bilibili.tv"}
SPACE_HOST = "space.bilibili.com"
LIVE_HOST = "live.bilibili.com"
SHORTLINK_HOSTS = ("b23.tv", "bili2233.cn", "bilibili.com", "bilibili.tv")
SHORTLINK_SOURCE_HOSTS = ("b23.tv", "bili2233.cn")


def _page(url: str) -> int:
    try:
        return max(1, int((parse_qs(urlparse(url).query).get("p") or ["1"])[0]))
    except ValueError, TypeError:
        return 1


def parse_url(url: str) -> dict[str, Any] | None:
    url = (url or "").strip()
    if not url:
        return None
    if BV_RE.fullmatch(url):
        return {"type": "video", "bvid": url, "page": 1, "url": url}
    try:
        parts = urlparse(url)
        host = (parts.hostname or "").rstrip(".").lower()
        if parts.scheme not in {"http", "https"} or not parts.netloc or parts.username or parts.password:
            return None
        _ = parts.port
    except ValueError:
        return None
    path = parts.path or "/"
    if host in PAGE_HOSTS:
        if match := PATH_BV_RE.match(path):
            return {"type": "video", "bvid": match.group(1), "page": _page(url), "url": url}
        if match := PATH_AV_RE.match(path):
            return {"type": "video", "bvid": av2bv(int(match.group(1))), "page": _page(url), "url": url}
    if host in PAGE_HOSTS and (match := SS_RE.match(path)):
        return {"type": "bangumi", "seasonId": int(match.group(1)[2:]), "url": url}
    if host in PAGE_HOSTS and (match := EP_RE.match(path)):
        return {"type": "bangumi", "epId": int(match.group(1)[2:]), "url": url}
    if host == SPACE_HOST and (match := SPACE_RE.match(path)):
        mid = int(match.group(1))
        if "collectiondetail" in path or "seriesdetail" in path:
            query = parse_qs(parts.query)
            sid = (query.get("sid") or query.get("season_id") or query.get("series_id") or [""])[0]
            kind = "season" if "collectiondetail" in path else "series"
            return {
                "type": "playlist",
                "kind": kind,
                "id": int(sid) if sid.isdigit() else sid,
                "mid": mid,
                "url": url,
            }
        return {"type": "user", "mid": mid, "url": url}
    if host == LIVE_HOST and (match := LIVE_RE.match(path)):
        return {"type": "live", "roomId": int(match.group(1)), "url": url}
    if host in PAGE_HOSTS and MEDIALIST_RE.match(path):
        query = parse_qs(parts.query)
        business = (query.get("business") or [""])[0]
        business_id = (query.get("business_id") or query.get("sid") or [""])[0]
        mid = (query.get("mid") or [""])[0]
        if business and business_id:
            return {
                "type": "playlist",
                "kind": "season" if business == "space_collection" else "series",
                "id": int(business_id) if business_id.isdigit() else business_id,
                "mid": int(mid) if mid.isdigit() else mid,
                "url": url,
            }
    if host in SHORTLINK_SOURCE_HOSTS and parts.path:
        return {"type": "shortlink", "url": url}
    return None


async def resolve(
    client: BiliClient,
    url: str,
    *,
    _depth: int = 0,
    _seen: frozenset[str] | None = None,
) -> dict[str, Any]:
    parsed = parse_url(url)
    if not parsed:
        raise ValueError("无法识别该链接，请粘贴 B 站视频/UP 主/直播间/番剧链接")
    if parsed.get("type") == "shortlink":
        if _depth >= 3:
            raise ValueError("短链接重定向次数过多")
        seen = set(_seen or ())
        source = str(parsed["url"])
        if source in seen:
            raise ValueError("短链接检测到循环重定向")
        seen.add(source)
        try:
            status, location = await client.get_external_redirect(
                parsed["url"], allowed_hosts=SHORTLINK_SOURCE_HOSTS
            )
        except UnsafeUrl as exc:
            raise ValueError("短链接地址不安全") from exc
        if status not in {301, 302, 303, 307, 308} or not location:
            raise ValueError("短链接解析失败")
        try:
            target = await validate_redirect(
                parsed["url"],
                location,
                allowed_hosts=SHORTLINK_HOSTS,
            )
        except UnsafeUrl as exc:
            raise ValueError("短链接重定向地址不安全") from exc
        if target in seen:
            raise ValueError("短链接检测到循环重定向")
        return await resolve(client, target, _depth=_depth + 1, _seen=frozenset(seen))
    return parsed
