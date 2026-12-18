from __future__ import annotations

from typing import Any

from .client import BiliClient, parse_int
from .parsers import live_item, video_item_from_archive

RCMD_URL = "https://api.bilibili.com/x/web-interface/index/top/rcmd"
POPULAR_URL = "https://api.bilibili.com/x/web-interface/popular"
RANKING_URL = "https://api.bilibili.com/x/web-interface/ranking/v2"
LIVE_RECOMMEND_URL = "https://api.bilibili.com/live/v1/room/get_user_recommend"
LIVE_RECOMMEND_URL = "https://api.live.bilibili.com/room/v1/room/get_user_recommend"

RANKING_CATEGORIES = [
    {"rid": 0, "name": "全站"},
    {"rid": 1, "name": "动画"},
    {"rid": 3, "name": "音乐"},
    {"rid": 4, "name": "游戏"},
    {"rid": 5, "name": "娱乐"},
    {"rid": 36, "name": "科技"},
    {"rid": 119, "name": "鬼畜"},
    {"rid": 129, "name": "舞蹈"},
    {"rid": 155, "name": "时尚"},
    {"rid": 160, "name": "生活"},
    {"rid": 168, "name": "国创相关"},
    {"rid": 181, "name": "影视"},
    {"rid": 188, "name": "数码"},
]


async def recommend(client: BiliClient, page: int = 1) -> dict[str, Any]:
    payload = await client.get_json(
        RCMD_URL,
        params={
            "fresh_type": 3,
            "ps": 12,
            "fresh_idx": page,
            "fresh_idx_1h": page,
            "feed_version": "V8",
            "homepage_ver": 1,
        },
        what="推荐",
    )
    data = payload.get("data") or {}
    items = []
    for raw in data.get("item") or []:
        if raw.get("goto") not in (None, "av", "recommend"):
            continue
        item = video_item_from_archive(raw, secret=client.settings.secret_key)
        if item["bvid"]:
            items.append(item)
    return {"items": items, "page": page, "hasMore": True}


async def popular(client: BiliClient, page: int = 1) -> dict[str, Any]:
    payload = await client.get_json(POPULAR_URL, params={"ps": 20, "pn": page}, what="热门")
    data = payload.get("data") or {}
    items = [video_item_from_archive(v, secret=client.settings.secret_key) for v in data.get("list") or []]
    return {
        "items": items,
        "page": page,
        "hasMore": bool(data.get("no_more") is not True),
        "total": parse_int(data.get("total")),
    }


async def ranking(client: BiliClient, rid: int = 0) -> dict[str, Any]:
    payload = await client.get_json(RANKING_URL, params={"rid": rid, "type": "all"}, what="排行榜")
    data = payload.get("data") or {}
    items = []
    for idx, raw in enumerate(data.get("list") or [], 1):
        item = video_item_from_archive(raw, secret=client.settings.secret_key)
        item["rank"] = idx
        item["badges"] = [f"NO.{idx}"] + item["badges"]
        items.append(item)
    return {"items": items, "categories": RANKING_CATEGORIES}


async def live_recommend(client: BiliClient) -> dict[str, Any]:
    payload = await client.get_json(
        LIVE_RECOMMEND_URL,
        params={"page_size": 30, "platform": "web"},
        referer="https://live.bilibili.com/",
        what="直播推荐",
    )
    data = payload.get("data") or []
    if isinstance(data, dict):
        data = data.get("list") or data.get("rooms") or []
    items = []
    for raw in data:
        if not isinstance(raw, dict):
            continue
        room = {
            "room_id": raw.get("roomid"),
            "title": raw.get("title"),
            "cover": raw.get("user_cover") or raw.get("cover") or raw.get("system_cover"),
            "uid": raw.get("uid"),
            "uname": raw.get("uname"),
            "online": raw.get("online"),
            "area_name": raw.get("area_v2_name"),
            "live_status": raw.get("live_status", 1),
            "tags": raw.get("tag") or raw.get("tags"),
            "face": raw.get("face"),
        }
        items.append(live_item(room, secret=client.settings.secret_key))
    return {"items": items}
