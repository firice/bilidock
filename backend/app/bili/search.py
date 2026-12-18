from __future__ import annotations

from typing import Any

from .client import BiliClient, parse_int
from .parsers import img, live_item, strip_html, user_item, video_item_from_archive

SEARCH_URL = "https://api.bilibili.com/x/web-interface/search/type"
SUGGEST_URL = "https://s.search.bilibili.com/main/suggest"

SEARCH_TYPES = {
    "video": "video",
    "user": "bili_user",
    "channel": "bili_user",
    "live": "live_room",
    "bangumi": "media_bangumi",
    "album": "media_bangumi",
    "movie": "media_ft",
    "article": "article",
    "topic": "topic",
}
SORT_OPTIONS = [
    {"value": "totalrank", "label": "综合排序"},
    {"value": "click", "label": "最多播放"},
    {"value": "pubdate", "label": "最新发布"},
    {"value": "dm", "label": "最多弹幕"},
    {"value": "scores", "label": "最多评论"},
    {"value": "stow", "label": "最多收藏"},
]
DURATION_OPTIONS = [
    {"value": "", "label": "全部时长"},
    {"value": "1", "label": "0-10 分钟"},
    {"value": "2", "label": "10-30 分钟"},
    {"value": "3", "label": "30-60 分钟"},
    {"value": "4", "label": "60 分钟以上"},
]


def _video(item: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    item = dict(item)
    item.setdefault("aid", item.get("id"))
    return video_item_from_archive(item, secret=secret)


def _media(item: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    return {
        "type": "bangumi",
        "seasonId": parse_int(item.get("season_id")),
        "mediaId": parse_int(item.get("media_id")),
        "epId": parse_int(item.get("eps", [{}])[0].get("id"))
        if isinstance(item.get("eps"), list) and item.get("eps")
        else 0,
        "title": strip_html(item.get("title")),
        "cover": img(item.get("cover"), secret),
        "score": float(item.get("score") or 0),
        "stat": {"view": parse_int(item.get("play")), "favorite": parse_int(item.get("favorites"))},
        "duration": 0,
        "owner": {"mid": 0, "name": "", "avatar": ""},
        "pubdate": 0,
        "badges": [
            item.get("season_type_name") or ("番剧" if item.get("season_type") == 1 else "影视"),
            item.get("index_show") or "",
        ],
        "extra": {"desc": strip_html(item.get("desc") or item.get("evaluate") or "")},
    }


def _live(item: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    return live_item(
        {
            "room_id": item.get("roomid"),
            "title": item.get("title"),
            "cover": item.get("cover") or item.get("user_cover") or item.get("pic"),
            "uid": item.get("uid"),
            "uname": item.get("uname"),
            "online": item.get("online"),
            "area_name": item.get("area_v2_name") or item.get("area"),
            "live_status": 1,
            "tags": item.get("tag") or item.get("tags"),
        },
        secret=secret,
    )


def _article(item: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    return {
        "type": "article",
        "id": parse_int(item.get("id")),
        "title": strip_html(item.get("title")),
        "cover": img(item.get("cover") or (item.get("image_urls") or [""])[0], secret),
        "desc": strip_html(item.get("desc")),
        "owner": {"mid": parse_int(item.get("mid")), "name": item.get("author") or "", "avatar": ""},
        "stat": {"view": parse_int(item.get("view")), "like": parse_int(item.get("like"))},
        "pubdate": parse_int(item.get("pub_time") or item.get("pubdate")),
        "badges": ["专栏"],
        "extra": {"url": "https://www.bilibili.com/read/cv" + str(item.get("id") or "")},
    }


def _topic(item: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    return {
        "type": "topic",
        "id": parse_int(item.get("id")),
        "title": strip_html(item.get("title")),
        "cover": img(item.get("cover"), secret),
        "desc": strip_html(item.get("description") or item.get("desc")),
        "owner": {"mid": 0, "name": "", "avatar": ""},
        "stat": {"view": parse_int(item.get("view")), "discuss": parse_int(item.get("discuss"))},
        "pubdate": 0,
        "badges": ["话题"],
        "extra": {"url": "https://www.bilibili.com/v/topic/" + str(item.get("id") or "")},
    }


async def search(
    client: BiliClient,
    keyword: str,
    *,
    kind: str = "video",
    page: int = 1,
    order: str = "",
    duration: str = "",
) -> dict[str, Any]:
    search_type = SEARCH_TYPES.get(kind, "video")
    params: dict[str, Any] = {"search_type": search_type, "keyword": keyword, "page": page, "page_size": 20}
    if order:
        params["order"] = order
    if duration and search_type == "video":
        params["duration"] = duration
    payload = await client.get_json(SEARCH_URL, params=params, what="搜索")
    data = payload.get("data") or {}
    results = data.get("result") or []
    items: list[dict[str, Any]] = []
    for item in results:
        item_type = item.get("type") or search_type
        if item_type == "video":
            items.append(_video(item, secret=client.settings.secret_key))
        elif item_type in ("media_bangumi", "media_ft"):
            items.append(_media(item, secret=client.settings.secret_key))
        elif item_type == "live_room":
            items.append(_live(item, secret=client.settings.secret_key))
        elif item_type == "bili_user":
            items.append(user_item(item, secret=client.settings.secret_key))
        elif item_type == "article":
            items.append(_article(item, secret=client.settings.secret_key))
        elif item_type == "topic":
            items.append(_topic(item, secret=client.settings.secret_key))
    num_pages = parse_int(data.get("numPages") or data.get("num_pages"))
    num_results = parse_int(data.get("numResults") or data.get("num_results"))
    return {
        "items": items,
        "page": page,
        "hasMore": page < num_pages if num_pages else len(results) >= params["page_size"],
        "total": num_results,
        "numPages": num_pages,
    }


async def suggest(client: BiliClient, term: str) -> list[str]:
    if not term.strip():
        return []
    resp = await client._http.get(
        SUGGEST_URL,
        params={"term": term},
        headers={"User-Agent": client.settings.user_agent, "Referer": "https://www.bilibili.com/"},
    )
    try:
        payload = resp.json()
    except Exception:
        return []
    out: list[str] = []
    result = payload.get("result") or {}
    if isinstance(result, dict):
        for tag in result.get("tag") or []:
            value = tag.get("value") or tag.get("term")
            if value and value not in out:
                out.append(value)
        for item in result.get("series") or []:
            value = item.get("value") if isinstance(item, dict) else str(item)
            if value and value not in out:
                out.append(value)
    elif isinstance(result, list):
        for item in result:
            value = item if isinstance(item, str) else (item.get("value") if isinstance(item, dict) else None)
            if value and value not in out:
                out.append(value)
    return out[:10]
