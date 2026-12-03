from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from .bili.client import BiliClient, av2bv

BV_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
AV_RE = re.compile(r"(?:^|/|\?)av(\d+)", re.I)
SS_RE = re.compile(r"/bangumi/play/(ss\d+)")
EP_RE = re.compile(r"/bangumi/play/(ep\d+)")
SPACE_RE = re.compile(r"space\.bilibili\.com/(\d+)")
LIVE_RE = re.compile(r"live\.bilibili\.com/(?:h5/)?(\d+)")
MEDIALIST_RE = re.compile(r"/medialist/(?:play|detail)/(\d+)?")


def _page(url: str) -> int:
    try:
        return max(1, int((parse_qs(urlparse(url).query).get("p") or ["1"])[0]))
    except (ValueError, TypeError):
        return 1


def parse_url(url: str) -> dict[str, Any] | None:
    url = (url or "").strip()
    if not url:
        return None
    if BV_RE.search(url):
        bvid = BV_RE.search(url).group(1)
        return {"type": "video", "bvid": bvid, "page": _page(url), "url": url}
    match = AV_RE.search(url)
    if match and "bilibili.com" in url:
        return {"type": "video", "bvid": av2bv(int(match.group(1))), "page": _page(url), "url": url}
    if match := SS_RE.search(url):
        return {"type": "bangumi", "seasonId": int(match.group(1)[2:]), "url": url}
    if match := EP_RE.search(url):
        return {"type": "bangumi", "epId": int(match.group(1)[2:]), "url": url}
    if "space.bilibili.com" in url and (match := SPACE_RE.search(url)):
        mid = int(match.group(1))
        if "collectiondetail" in url or "seriesdetail" in url:
            query = parse_qs(urlparse(url).query)
            sid = (query.get("sid") or query.get("season_id") or query.get("series_id") or [""])[0]
            kind = "season" if "collectiondetail" in url else "series"
            return {
                "type": "playlist",
                "kind": kind,
                "id": int(sid) if sid.isdigit() else sid,
                "mid": mid,
                "url": url,
            }
        return {"type": "user", "mid": mid, "url": url}
    if "live.bilibili.com" in url and (match := LIVE_RE.search(url)):
        return {"type": "live", "roomId": int(match.group(1)), "url": url}
    if "/medialist/" in url:
        query = parse_qs(urlparse(url).query)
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
    if "b23.tv" in url or "bili2233.cn" in url:
        return {"type": "shortlink", "url": url}
    return None


async def resolve(client: BiliClient, url: str) -> dict[str, Any]:
    parsed = parse_url(url)
    if not parsed:
        raise ValueError("无法识别该链接，请粘贴 B 站视频/UP 主/直播间/番剧链接")
    if parsed.get("type") == "shortlink":
        response = await client._http.get(
            parsed["url"],
            headers={"User-Agent": client.settings.user_agent},
            follow_redirects=False,
        )
        location = response.headers.get("location")
        if not location:
            raise ValueError("短链接解析失败")
        return await resolve(client, location)
    return parsed
