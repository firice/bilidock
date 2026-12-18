from __future__ import annotations

from typing import Any

from .client import BiliClient, parse_int
from .errors import NotFoundError
from .parsers import img, video_item_from_archive, video_item_from_media
from .user import get_profile

SEASON_URL = "https://api.bilibili.com/x/polymer/web-space/seasons_archives_list"
SERIES_URL = "https://api.bilibili.com/x/series/archives"
FAV_URL = "https://api.bilibili.com/x/v3/fav/resource/list"
FAV_CREATED_URL = "https://api.bilibili.com/x/v3/fav/folder/created/list-all"
FAV_COLLECTED_URL = "https://api.bilibili.com/x/v3/fav/folder/collected/list"
COLLECTION_PAGE_SIZE = 20
MAX_COLLECTION_PAGES = 100


def _owner(
    meta: dict[str, Any], fallback: dict[str, Any] | None = None, *, secret: str = ""
) -> dict[str, Any]:
    fallback = fallback or {}
    upper = meta.get("upper") or {}
    return {
        "mid": parse_int(upper.get("mid") or meta.get("mid") or fallback.get("mid")),
        "name": upper.get("name") or meta.get("name") or fallback.get("name") or "",
        "avatar": img(upper.get("face") or fallback.get("avatar"), secret),
    }


async def get_season(client: BiliClient, mid: int, season_id: int, page: int = 1) -> dict[str, Any]:
    payload = await client.get_json(
        SEASON_URL,
        params={
            "mid": mid,
            "season_id": season_id,
            "sort_reverse": "false",
            "page_num": page,
            "page_size": 30,
            "web_location": 333.1387,
        },
        referer="https://space.bilibili.com/",
        what="合集",
    )
    data = payload.get("data") or {}
    meta = data.get("meta") or {}
    page_info = data.get("page") or {}
    if not meta and not data.get("archives"):
        raise NotFoundError("合集不存在")
    archives = data.get("archives") or []
    owner = _owner(meta, secret=client.settings.secret_key)
    if not owner["name"] and owner["mid"]:
        try:
            profile = await get_profile(client, owner["mid"])
            owner = {"mid": profile["mid"], "name": profile["name"], "avatar": profile["avatar"]}
        except Exception:
            pass
    items = [video_item_from_archive(a, owner=owner, secret=client.settings.secret_key) for a in archives]
    total = parse_int(meta.get("total") or page_info.get("total"))
    page_size = parse_int(page_info.get("page_size"), 30) or 30
    current_page = parse_int(page_info.get("page_num"), page) or page
    return {
        "type": "season",
        "id": season_id,
        "mid": parse_int(meta.get("mid") or mid),
        "title": meta.get("name") or "合集",
        "cover": img(meta.get("cover"), client.settings.secret_key),
        "desc": meta.get("description") or "",
        "owner": owner,
        "count": total,
        "page": page,
        "hasMore": current_page * page_size < total if total else len(archives) >= page_size,
        "items": [i for i in items if i["bvid"]],
    }


async def get_series(client: BiliClient, mid: int, series_id: int, page: int = 1) -> dict[str, Any]:
    payload = await client.get_json(
        SERIES_URL,
        params={"mid": mid, "series_id": series_id, "only_normal": "true", "sort": "desc", "pn": page, "ps": 30},
        referer="https://space.bilibili.com/",
        what="系列",
    )
    data = payload.get("data") or {}
    archives = data.get("archives") or []
    meta = data.get("meta") or {}
    page_info = data.get("page") or {}
    total = parse_int(page_info.get("total") or page_info.get("count"))
    page_size = parse_int(page_info.get("size"), 30) or 30
    current_page = parse_int(page_info.get("num"), page) or page
    owner = _owner(meta, {"mid": mid}, secret=client.settings.secret_key)
    if owner["mid"] and not owner["name"]:
        try:
            profile = await get_profile(client, owner["mid"])
            owner = {"mid": profile["mid"], "name": profile["name"], "avatar": profile["avatar"]}
        except Exception:
            pass
    items = [video_item_from_archive(a, owner=owner, secret=client.settings.secret_key) for a in archives]
    return {
        "type": "series",
        "id": series_id,
        "mid": mid,
        "title": meta.get("name") or "系列",
        "cover": img(meta.get("cover") or (archives[0].get("pic") if archives else ""), client.settings.secret_key),
        "desc": meta.get("description") or "",
        "owner": owner,
        "count": total,
        "page": page,
        "hasMore": current_page * page_size < total if total else len(archives) >= page_size,
        "items": [i for i in items if i["bvid"]],
    }


async def get_fav(client: BiliClient, media_id: int, page: int = 1) -> dict[str, Any]:
    payload = await client.get_json(
        FAV_URL,
        params={
            "media_id": media_id,
            "pn": page,
            "ps": 20,
            "platform": "web",
            "keyword": "",
            "order": "mtime",
            "type": 0,
            "tid": 0,
        },
        referer="https://www.bilibili.com/",
        what="收藏夹",
    )
    data = payload.get("data") or {}
    info = data.get("info") or {}
    if not info and not data.get("medias"):
        raise NotFoundError("收藏夹不存在或不可见")
    medias = data.get("medias") or []
    items = [
        video_item_from_media(m, secret=client.settings.secret_key)
        for m in medias
        if m.get("bvid") and m.get("type") in (2, 21, None)
    ]
    upper = info.get("upper") or {}
    page_info = data.get("page") or {}
    total = parse_int(info.get("media_count") or data.get("count") or page_info.get("total"))
    page_size = parse_int(page_info.get("size") or page_info.get("page_size"), 20) or 20
    current_page = parse_int(page_info.get("num") or page_info.get("page_num"), page) or page
    has_more = data.get("has_more")
    if has_more is None:
        has_more = data.get("hasMore")
    if has_more is None:
        has_more = current_page * page_size < total if total else len(medias) >= page_size
    return {
        "type": "fav",
        "id": media_id,
        "mid": parse_int(upper.get("mid")),
        "title": info.get("title") or "收藏夹",
        "cover": img(info.get("cover"), client.settings.secret_key),
        "desc": info.get("intro") or "",
        "owner": {
            "mid": parse_int(upper.get("mid")),
            "name": upper.get("name") or "",
            "avatar": img(upper.get("face"), client.settings.secret_key),
        },
        "count": total,
        "page": page,
        "hasMore": bool(has_more),
        "items": [i for i in items if i["bvid"]],
    }


async def get_my_fav_folders(client: BiliClient) -> list[dict[str, Any]]:
    mid = client.user_cookies.get("DedeUserID")
    if not client.logged_in or not mid:
        return []
    created = await client.get_json(FAV_CREATED_URL, params={"up_mid": mid}, need_login=True, what="收藏夹列表")
    collected_folders: list[dict[str, Any]] = []
    page_num = 1
    while page_num <= MAX_COLLECTION_PAGES:
        collected = await client.get_json(
            FAV_COLLECTED_URL,
            params={
                "up_mid": mid,
                "pn": page_num,
                "ps": COLLECTION_PAGE_SIZE,
                "platform": "web",
            },
            need_login=True,
            what="订阅收藏夹",
        )
        collected_data = collected.get("data") or {}
        page_folders = collected_data.get("list") or []
        collected_folders.extend(page_folders)
        total = parse_int(collected_data.get("count"))
        if not page_folders or (total and len(collected_folders) >= total) or len(page_folders) < COLLECTION_PAGE_SIZE:
            break
        page_num += 1
    out: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for folder in (created.get("data") or {}).get("list") or []:
        folder_id = parse_int(folder.get("id"))
        if not folder_id or folder_id in seen_ids:
            continue
        seen_ids.add(folder_id)
        out.append(
            {
                "id": folder_id,
                "title": folder.get("title") or "",
                "count": parse_int(folder.get("media_count")),
                "cover": img(folder.get("cover"), client.settings.secret_key),
                "mid": parse_int(mid),
                "owned": True,
                "favState": parse_int(folder.get("fav_state")),
            }
        )
    for folder in collected_folders:
        folder_id = parse_int(folder.get("id"))
        if not folder_id or folder_id in seen_ids:
            continue
        seen_ids.add(folder_id)
        out.append(
            {
                "id": folder_id,
                "title": folder.get("title") or "",
                "count": parse_int(folder.get("media_count")),
                "cover": img(folder.get("cover"), client.settings.secret_key),
                "mid": parse_int((folder.get("upper") or {}).get("mid")),
                "owned": False,
                "favState": parse_int(folder.get("fav_state")),
            }
        )
    return out
