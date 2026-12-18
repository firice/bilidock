from __future__ import annotations

import hashlib
import time
import urllib.parse
from typing import Any

from .client import BiliClient, dm_img_params, parse_int
from .errors import RiskControlError, UpstreamError
from .parsers import img, video_item_from_archive

CARD_URL = "https://api.bilibili.com/x/web-interface/card"
LIVE_STATUS_URL = "https://api.live.bilibili.com/room/v1/Room/get_status_info_by_uids"
SPACE_SEARCH_URL = "https://api.bilibili.com/x/space/wbi/arc/search"
REC_ARCHIVES_URL = "https://api.bilibili.com/x/series/recArchivesByKeywords"
APP_CURSOR_URL = "https://app.bilibili.com/x/v2/space/archive/cursor"
SEASONS_SERIES_URL = "https://api.bilibili.com/x/polymer/web-space/seasons_series_list"

APP_KEY = "1d8b6e7d45233436"
APP_SEC = "560c52ccd288fed045859ed18bffd973"


def _quote(value: Any) -> str:
    return urllib.parse.quote(str(value), safe="")


def app_sign(params: dict[str, Any]) -> str:
    signed = dict(params)
    signed["appkey"] = APP_KEY
    query = "&".join(f"{_quote(k)}={_quote(signed[k])}" for k in sorted(signed))
    return hashlib.md5((query + APP_SEC).encode("utf-8")).hexdigest()


def parse_app_item(
    item: dict[str, Any], owner: dict[str, Any] | None = None, *, secret: str = ""
) -> dict[str, Any]:
    goto = item.get("goto") or ""
    aid = parse_int(item.get("param")) if goto == "av" else parse_int(item.get("aid") or item.get("param"))
    return video_item_from_archive(
        {
            "aid": aid,
            "bvid": item.get("bvid"),
            "title": item.get("title"),
            "pic": item.get("cover") or item.get("pic"),
            "duration": item.get("duration"),
            "ctime": item.get("ctime") or item.get("pubdate"),
            "stat": {
                "view": item.get("play"),
                "danmaku": item.get("danmaku"),
                "like": item.get("like"),
            },
        },
        owner=owner,
        secret=secret,
    )


async def get_profile(client: BiliClient, mid: int) -> dict[str, Any]:
    card_payload = await client.get_json(
        CARD_URL, params={"mid": mid, "photo": "true"}, referer="https://space.bilibili.com/", what="用户信息"
    )
    data = card_payload.get("data") or {}
    card = data.get("card") or {}
    space = data.get("space") or {}
    if not card:
        from .errors import NotFoundError

        raise NotFoundError("用户不存在")
    live = None
    try:
        live_payload = await client.get_json(
            LIVE_STATUS_URL, params={"uids[]": mid}, referer="https://live.bilibili.com/", what="直播间状态"
        )
        live_data = (live_payload.get("data") or {}).get(str(mid)) or {}
        if live_data:
            live = {
                "roomId": parse_int(live_data.get("room_id")),
                "liveStatus": parse_int(live_data.get("live_status")),
                "title": live_data.get("title") or "",
                "cover": img(live_data.get("cover_from_user") or live_data.get("cover"), client.settings.secret_key),
                "online": parse_int(live_data.get("online")),
                "area": live_data.get("area_name") or "",
            }
    except Exception:
        live = None
    official = card.get("official_verify") or {}
    vip = card.get("vip") or {}
    return {
        "mid": parse_int(card.get("mid")),
        "name": card.get("name") or "",
        "avatar": img(card.get("face"), client.settings.secret_key),
        "banner": img(space.get("l_img") or space.get("s_img"), client.settings.secret_key),
        "sign": card.get("sign") or "",
        "fans": parse_int(card.get("fans") or data.get("follower")),
        "following": parse_int(data.get("following") or card.get("attention")),
        "likes": parse_int(data.get("like_num") or card.get("likes")),
        "archiveCount": parse_int(data.get("archive_count") or card.get("archive_count")),
        "level": parse_int((card.get("level_info") or {}).get("current_level")),
        "vip": bool(vip.get("vipStatus")),
        "official": official.get("desc") or "",
        "officialType": parse_int(official.get("type")),
        "live": live,
        "isSelf": client.logged_in and str(client.user_cookies.get("DedeUserID", "")) == str(mid),
    }


async def _videos_app(client: BiliClient, mid: int, order: str, last_aid: int = 0) -> dict[str, Any]:
    params: dict[str, Any] = {
        "vmid": mid,
        "order": order,
        "mobi_app": "android",
        "ts": int(time.time()),
    }
    if last_aid:
        params["aid"] = last_aid
    params["appkey"] = APP_KEY
    params["sign"] = app_sign(params)
    payload = await client.get_json(
        APP_CURSOR_URL,
        params=params,
        referer="https://space.bilibili.com/",
        what="用户投稿",
    )
    data = payload.get("data") or {}
    raw_items = data.get("item") or []
    owner = {"mid": mid, "name": "", "face": ""}
    items = [parse_app_item(item, owner, secret=client.settings.secret_key) for item in raw_items]
    has_next = data.get("has_next")
    next_aid = 0
    for raw_item, parsed_item in reversed(list(zip(raw_items, items, strict=False))):
        if not parsed_item["bvid"]:
            continue
        next_aid = parse_int(raw_item.get("param")) or parse_int(parsed_item.get("aid"))
        if next_aid:
            break
    has_more = bool(has_next) if has_next is not None else len(raw_items) >= (19 if last_aid else 20)
    if last_aid and next_aid == last_aid:
        has_more = False
    return {
        "items": [i for i in items if i["bvid"]],
        "lastAid": next_aid,
        "hasMore": has_more,
    }


async def _videos_search(
    client: BiliClient, mid: int, order: str, page: int, profile: dict[str, Any]
) -> dict[str, Any]:
    payload = await client.get_json(
        REC_ARCHIVES_URL,
        params={"mid": mid, "keywords": "", "order": order, "pn": page, "ps": 20},
        wbi=True,
        referer="https://space.bilibili.com/",
        what="用户投稿",
    )
    data = payload.get("data") or {}
    archives = data.get("archives") or []
    owner = {"mid": mid, "name": profile.get("name", ""), "face": profile.get("avatar", "")}
    items = [video_item_from_archive(a, owner=owner, secret=client.settings.secret_key) for a in archives]
    page_info = data.get("page") or {}
    total = parse_int(page_info.get("total"))
    page_size = parse_int(page_info.get("size"), 20) or 20
    current_page = parse_int(page_info.get("num"), page) or page
    has_more = current_page * page_size < total if total else len(archives) >= page_size
    return {"items": [i for i in items if i["bvid"]], "hasMore": has_more}


async def get_videos(
    client: BiliClient,
    mid: int,
    *,
    page: int = 1,
    order: str = "pubdate",
    last_aid: int = 0,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    order = "click" if order == "click" else "pubdate"
    if page > 1 and not last_aid:
        last_aid = 0
    errors: list[str] = []
    if page == 1 or last_aid:
        try:
            result = await _videos_app(client, mid, order, last_aid if page > 1 else 0)
            if result["items"] or page == 1:
                return {**result, "page": page, "order": order}
        except (RiskControlError, UpstreamError) as exc:
            errors.append(str(exc))
    try:
        result = await _videos_search(client, mid, order, page, profile or {})
        return {**result, "page": page, "order": order, "lastAid": 0}
    except (RiskControlError, UpstreamError) as exc:
        errors.append(str(exc))

    try:
        payload = await client.get_json(
            SPACE_SEARCH_URL,
            params={
                "mid": mid,
                "order": order,
                "ps": 25,
                "pn": page,
                "order_avoided": "true",
                "platform": "web",
                "web_location": "333.1387",
                **dm_img_params(),
            },
            wbi=True,
            referer="https://space.bilibili.com/",
            what="用户投稿",
        )
        response_data = payload.get("data") or {}
        vlist = (response_data.get("list") or {}).get("vlist") or []
        page_info = response_data.get("page") or {}
        owner = {"mid": mid, "name": (profile or {}).get("name", ""), "face": (profile or {}).get("avatar", "")}
        items = [video_item_from_archive(v, owner=owner, secret=client.settings.secret_key) for v in vlist]
        total = parse_int(page_info.get("count") or page_info.get("total"))
        page_size = parse_int(page_info.get("ps") or page_info.get("page_size"), 25) or 25
        current_page = parse_int(page_info.get("pn") or page_info.get("page"), page) or page
        has_more = current_page * page_size < total if total else len(vlist) >= page_size
        return {"items": items, "page": page, "order": order, "hasMore": has_more, "lastAid": 0}
    except (RiskControlError, UpstreamError) as exc:
        errors.append(str(exc))
    raise RiskControlError("B 站暂时限制了该 UP 主投稿列表的访问，请登录后重试")


async def get_collections(client: BiliClient, mid: int) -> dict[str, Any]:
    seasons: list[dict[str, Any]] = []
    series_items: list[dict[str, Any]] = []
    page_num = 1
    page_size = 20
    seen_pages: set[tuple[int, int, int]] = set()
    while page_num <= 100:
        payload = await client.get_json(
            SEASONS_SERIES_URL,
            params={"mid": mid, "page_num": page_num, "page_size": page_size, "web_location": 333.1387},
            referer="https://space.bilibili.com/",
            what="合集与系列",
        )
        data = payload.get("data") or {}
        lists = data.get("items_lists") or {}
        page_info = lists.get("page") or {}
        page_seasons = lists.get("seasons_list") or []
        page_series = lists.get("series_list") or []
        total = parse_int(page_info.get("total"))
        response_size = parse_int(page_info.get("page_size"), page_size) or page_size
        current_page = parse_int(page_info.get("page_num"), page_num) or page_num
        page_key = (current_page, total, response_size)
        if page_key in seen_pages:
            break
        seen_pages.add(page_key)
        seasons.extend(page_seasons)
        series_items.extend(page_series)
        if not page_seasons and not page_series:
            break
        if total and current_page * response_size >= total:
            break
        if not total and len(page_seasons) + len(page_series) < response_size:
            break
        page_num += 1

    out: list[dict[str, Any]] = []
    for season in seasons:
        meta = season.get("meta") or {}
        out.append(
            {
                "type": "season",
                "id": parse_int(meta.get("season_id")),
                "mid": mid,
                "title": meta.get("name") or "",
                "cover": img(meta.get("cover"), client.settings.secret_key),
                "count": parse_int(meta.get("total")),
                "desc": meta.get("description") or "",
                "items": [
                    video_item_from_archive(a, secret=client.settings.secret_key)
                    for a in season.get("archives") or []
                ],
            }
        )
    for series in series_items:
        meta = series.get("meta") or {}
        out.append(
            {
                "type": "series",
                "id": parse_int(meta.get("series_id")),
                "mid": mid,
                "title": meta.get("name") or "",
                "cover": img(meta.get("cover"), client.settings.secret_key),
                "count": parse_int(meta.get("total")),
                "desc": meta.get("description") or "",
                "items": [
                    video_item_from_archive(a, secret=client.settings.secret_key)
                    for a in series.get("archives") or []
                ],
            }
        )
    return {"items": out}
