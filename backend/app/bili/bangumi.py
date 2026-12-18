from __future__ import annotations

import time
from typing import Any

from .client import BiliClient, parse_int
from .errors import NotFoundError
from .parsers import img, strip_html

SEASON_URL = "https://api.bilibili.com/pgc/view/web/season"


def _episode(ep: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    ep_id = parse_int(ep.get("ep_id") or ep.get("id"))
    return {
        "epId": ep_id,
        "id": ep_id,
        "aid": parse_int(ep.get("aid")),
        "bvid": ep.get("bvid") or "",
        "cid": parse_int(ep.get("cid")),
        "title": ep.get("title") or "",
        "longTitle": strip_html(ep.get("long_title") or ep.get("share_copy") or ""),
        "cover": img(ep.get("cover"), secret),
        "duration": parse_int(ep.get("duration")) // 1000
        if parse_int(ep.get("duration")) > 10000
        else parse_int(ep.get("duration")),
        "pubTime": parse_int(ep.get("pub_time")),
        "badge": ep.get("badge") or "",
        "status": parse_int(ep.get("status")),
    }


async def get_season(client: BiliClient, season_id: int | None = None, ep_id: int | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if ep_id:
        params["ep_id"] = ep_id
    elif season_id:
        params["season_id"] = season_id
    else:
        raise ValueError("season_id or ep_id required")
    payload = await client.get_json(SEASON_URL, params=params, what="番剧信息")
    result = payload.get("result") or {}
    if not result:
        raise NotFoundError("番剧不存在")
    episodes = [_episode(e, secret=client.settings.secret_key) for e in result.get("episodes") or []]
    for section in result.get("section") or []:
        for ep in section.get("episodes") or []:
            item = _episode(ep, secret=client.settings.secret_key)
            item["section"] = section.get("title") or "其他"
            episodes.append(item)
    current_ep = None
    if ep_id:
        current_ep = next((e for e in episodes if e["epId"] == ep_id), None)
    if current_ep is None and episodes:
        current_ep = next((e for e in episodes if e["status"] == 2), episodes[0])
    rating = result.get("rating") or {}
    stat = result.get("stat") or {}
    up = result.get("up_info") or {}
    publish = result.get("publish") or {}
    new_ep = result.get("new_ep") or {}
    return {
        "seasonId": parse_int(result.get("season_id") or season_id),
        "title": strip_html(result.get("title")),
        "cover": img(result.get("cover"), client.settings.secret_key),
        "desc": result.get("evaluate") or "",
        "subtitle": result.get("subtitle") or "",
        "score": float(rating.get("score") or 0),
        "scoreCount": parse_int(rating.get("count")),
        "stat": {
            "view": parse_int(stat.get("views")),
            "danmaku": parse_int(stat.get("danmakus")),
            "favorite": parse_int(stat.get("favorite")),
            "like": parse_int(stat.get("likes")),
            "coin": parse_int(stat.get("coins")),
            "share": parse_int(stat.get("share")),
        },
        "bgmType": result.get("season_type_name") or "番剧",
        "areas": [a.get("name") for a in result.get("areas") or [] if isinstance(a, dict)],
        "styles": [s for s in result.get("styles") or [] if isinstance(s, str)],
        "publishTime": publish.get("pub_time") or "",
        "platform": publish.get("platform") or "",
        "newEp": new_ep.get("desc") or "",
        "episodes": episodes,
        "currentEp": current_ep,
        "upInfo": {
            "mid": parse_int(up.get("mid")),
            "name": up.get("uname") or "",
            "avatar": img(up.get("avatar"), client.settings.secret_key),
        },
        "seasons": [
            {
                "seasonId": parse_int(s.get("season_id")),
                "title": s.get("title") or "",
                "cover": img(s.get("cover"), client.settings.secret_key),
            }
            for s in result.get("seasons") or []
        ],
    }


TIMELINE_URL = "https://api.bilibili.com/pgc/web/timeline"


def _clock(ts: int) -> str:

    if not ts:
        return ""
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(ts))
    except OverflowError, OSError, ValueError:
        return ""


def _timeline_episode(item: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    season_id = parse_int(item.get("season_id"))
    ep_id = parse_int(item.get("episode_id") or item.get("ep_id"))
    return {
        "seasonId": season_id,
        "epId": ep_id,
        "title": strip_html(item.get("title") or ""),
        "cover": img(item.get("cover") or "", secret),
        "pubIndex": (item.get("pub_index") or "").strip(),
        "pubTime": _clock(parse_int(item.get("pub_ts"))),
        "pubTs": parse_int(item.get("pub_ts")),
        "pubDate": item.get("pub_time") or "",
        "published": bool(parse_int(item.get("published"))),
        "delay": bool(parse_int(item.get("delay"))),
        "delayReason": item.get("delay_reason") or "",
        "seasonUrl": f"/api/bangumi/{season_id}" if season_id else "",
        "epUrl": f"/api/bangumi/ep/{ep_id}" if ep_id else "",
    }


async def get_timeline(client: BiliClient, before: int = 0, after: int = 3, types: str = "1") -> dict[str, Any]:

    params = {"types": types, "before": before, "after": after}
    payload = await client.get_json(TIMELINE_URL, params=params, what="番剧时间表")
    days: list[dict[str, Any]] = []
    for entry in payload.get("result") or []:
        if not isinstance(entry, dict):
            continue
        episodes = [
            _timeline_episode(item, secret=client.settings.secret_key)
            for item in entry.get("episodes") or []
            if isinstance(item, dict)
        ]
        days.append(
            {
                "date": entry.get("date") or "",
                "dateTs": parse_int(entry.get("date_ts")),
                "dayOfWeek": parse_int(entry.get("day_of_week")),
                "isToday": bool(parse_int(entry.get("is_today"))),
                "episodes": episodes,
            }
        )
    return {
        "days": days,
        "count": sum(len(day["episodes"]) for day in days),
        "types": types,
    }
