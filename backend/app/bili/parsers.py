from __future__ import annotations

import html
import re
import time
from typing import Any

from ..media_token import image_proxied
from .client import parse_int

_TAG_RE = re.compile(r"<[^>]+>")


def https(url: str | None) -> str:
    if not url:
        return ""
    url = url.strip()
    if url.startswith("//"):
        return "https:" + url
    return url.replace("http://", "https://", 1)


def img(url: str | None, secret: str = "") -> str:

    raw = https(url)
    return image_proxied(raw, secret) if raw else ""


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    return html.unescape(_TAG_RE.sub("", text)).strip()


def duration_of(value: Any) -> int:

    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    text = str(value).strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    parts = text.split(":")
    try:
        nums = [int(float(p)) for p in parts]
    except ValueError:
        return 0
    total = 0
    for n in nums:
        total = total * 60 + n
    return total


def stat_of(stat: dict[str, Any] | None) -> dict[str, int]:
    stat = stat or {}
    return {
        "view": parse_int(stat.get("view") or stat.get("play") or stat.get("vv")),
        "danmaku": parse_int(stat.get("danmaku") or stat.get("danmaku_count") or stat.get("video_review")),
        "like": parse_int(stat.get("like")),
        "reply": parse_int(stat.get("reply") or stat.get("comment")),
        "favorite": parse_int(stat.get("favorite") or stat.get("favorites")),
        "coin": parse_int(stat.get("coin")),
        "share": parse_int(stat.get("share")),
    }


def owner_of(
    owner: dict[str, Any] | None, *, avatar_key: str = "face", secret: str = ""
) -> dict[str, Any]:
    owner = owner or {}
    return {
        "mid": parse_int(owner.get("mid") or owner.get("uid")),
        "name": owner.get("name") or owner.get("uname") or "",
        "avatar": img(
            owner.get(avatar_key) or owner.get("avatar") or owner.get("upic") or "", secret
        ),
    }


def video_item_from_view(data: dict[str, Any], *, page: int = 1, secret: str = "") -> dict[str, Any]:
    pages = data.get("pages") or []
    current = pages[page - 1] if 0 < page <= len(pages) else (pages[0] if pages else {})
    return {
        "type": "video",
        "bvid": data.get("bvid") or "",
        "aid": parse_int(data.get("aid")),
        "cid": parse_int(current.get("cid") or data.get("cid")),
        "title": strip_html(data.get("title")),
        "cover": img(data.get("pic") or data.get("cover"), secret),
        "duration": duration_of(data.get("duration")) or duration_of(current.get("duration")),
        "owner": owner_of(data.get("owner"), secret=secret),
        "stat": stat_of(data.get("stat")),
        "pubdate": parse_int(data.get("pubdate") or data.get("ctime")),
        "page": page,
        "badges": _badges_for_view(data),
        "extra": {
            "desc": data.get("desc") or "",
            "isPaid": bool(data.get("is_paid") or data.get("is_upower_exclusive")),
            "tname": data.get("tname") or "",
        },
    }


def _badges_for_view(data: dict[str, Any]) -> list[str]:
    badges: list[str] = []
    if parse_int(data.get("is_upower_exclusive")):
        badges.append("充电专属")
    if parse_int(data.get("is_paid")):
        badges.append("付费")
    if parse_int((data.get("rights") or {}).get("pay")):
        badges.append("付费")
    if parse_int(data.get("attribute")) == 1:
        badges.append("充电")
    return badges


TITLE_PLACEHOLDERS = {"视频已失效", "已失效视频", "你感兴趣的视频", "该视频已失效", ""}


def video_item_from_archive(
    item: dict[str, Any], *, owner: dict[str, Any] | None = None, secret: str = ""
) -> dict[str, Any]:

    item = item or {}
    bvid = item.get("bvid") or ""
    aid = parse_int(item.get("aid") or item.get("id") or item.get("param"))
    if not bvid and aid:
        try:
            from .client import av2bv

            bvid = av2bv(aid)
        except Exception:
            bvid = ""
    pubdate = parse_int(item.get("pubdate") or item.get("ctime") or item.get("created"))
    stat = item.get("stat") or {}
    if not stat:
        stat = {
            "view": item.get("play") or item.get("view"),
            "danmaku": item.get("danmaku") or item.get("video_review"),
            "like": item.get("like"),
            "reply": item.get("review") or item.get("comment"),
            "favorite": item.get("favorites") or item.get("favorite"),
        }
    owner_info = owner_of(
        owner
        or item.get("owner")
        or {
            "mid": item.get("mid") or item.get("uid"),
            "name": item.get("author") or item.get("uname") or item.get("name"),
            "face": item.get("upic") or item.get("face") or item.get("author_face"),
        },
        secret=secret,
    )
    title = item.get("title") or item.get("name") or ""
    if isinstance(title, str) and "<" in title:
        title = strip_html(title)
    cover = item.get("pic") or item.get("cover") or item.get("first_frame") or item.get("thumbnail") or ""
    duration = duration_of(item.get("duration") or item.get("length"))
    badges: list[str] = []
    if item.get("is_pay") or item.get("is_paid"):
        badges.append("付费")
    if item.get("is_union_video"):
        badges.append("联合投稿")
    if item.get("badge") in ("原创", "新"):
        badges.append(str(item.get("badge")))
    clean_title = strip_html(title)

    title_missing = clean_title.strip() in TITLE_PLACEHOLDERS
    return {
        "type": "video",
        "bvid": bvid,
        "aid": aid,
        "cid": parse_int(item.get("cid")),
        "title": clean_title,
        "titleMissing": title_missing,
        "cover": img(cover, secret),
        "duration": duration,
        "owner": owner_info,
        "stat": stat_of(stat),
        "pubdate": pubdate,
        "page": parse_int(item.get("page") or 1, 1),
        "badges": badges,
        "extra": {"desc": item.get("desc") or ""},
    }


def video_item_from_media(media: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    return video_item_from_archive(
        {
            "bvid": media.get("bvid") or media.get("bv_id"),
            "aid": media.get("id"),
            "title": media.get("title"),
            "cover": media.get("cover"),
            "duration": media.get("duration"),
            "pubdate": media.get("pubtime") or media.get("ctime"),
            "stat": media.get("cnt_info") or media.get("stat"),
        },
        owner=media.get("upper"),
        secret=secret,
    )


def live_item(room: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    room = room or {}
    room_id = parse_int(room.get("room_id") or room.get("roomid") or room.get("id"))
    online = parse_int(room.get("online") or room.get("watched_show"))
    return {
        "type": "live",
        "roomId": room_id,
        "title": strip_html(room.get("title")),
        "cover": img(
            room.get("cover")
            or room.get("cover_from_user")
            or room.get("user_cover")
            or room.get("system_cover"),
            secret,
        ),
        "owner": {
            "mid": parse_int(room.get("uid") or room.get("mid")),
            "name": room.get("uname") or room.get("name") or "",
            "avatar": img(room.get("face") or room.get("uface") or "", secret),
        },
        "stat": {"online": online, "view": online},
        "area": room.get("area_name") or room.get("area_v2_name") or "",
        "liveStatus": parse_int(room.get("live_status") if room.get("live_status") is not None else 1),
        "badges": ["直播中"] if parse_int(room.get("live_status", 1)) != 0 else ["未开播"],
        "extra": {"tags": room.get("tags") or room.get("tag_name") or ""},
    }


def user_item(user: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    user = user or {}
    mid = parse_int(user.get("mid") or user.get("uid"))
    return {
        "type": "user",
        "mid": mid,
        "name": user.get("uname") or user.get("name") or "",
        "avatar": img(user.get("upic") or user.get("face") or user.get("avatar"), secret),
        "sign": user.get("usign") or user.get("sign") or "",
        "fans": parse_int(user.get("fans")),
        "videos": parse_int(user.get("videos")),
        "level": parse_int(user.get("level")),
        "badges": ["UP 主"],
    }


def bangumi_item(data: dict[str, Any], *, secret: str = "") -> dict[str, Any]:
    data = data or {}
    season_id = parse_int(data.get("season_id") or data.get("seasonId"))
    return {
        "type": "bangumi",
        "seasonId": season_id,
        "epId": parse_int(data.get("ep_id") or data.get("epId")),
        "title": strip_html(data.get("title")),
        "cover": img(data.get("cover"), secret),
        "score": (data.get("rating") or {}).get("score") or data.get("score") or 0,
        "stat": stat_of(data.get("stat")),
        "duration": duration_of(data.get("duration")),
        "owner": owner_of(data.get("up_info") or data.get("rights"), secret=secret),
        "pubdate": int(time.time()),
        "badges": [data.get("season_type_name") or "番剧"],
        "extra": {"desc": data.get("evaluate") or data.get("desc") or ""},
    }
