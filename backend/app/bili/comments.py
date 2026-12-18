from __future__ import annotations

import json
from typing import Any

from .client import MOBILE_UA, BiliClient, parse_int
from .errors import NotFoundError
from .parsers import img, strip_html

COMMENT_MAIN_URL = "https://api.bilibili.com/x/v2/reply/main"
REPLY_URL = "https://api.bilibili.com/x/v2/reply/reply"


COMMENT_PAGE_SIZE = 20
COMMENT_PAGE_SIZE_MIN = 10
COMMENT_PAGE_SIZE_MAX = 30


REPLY_PAGE_SIZE = 20
REPLY_PAGE_SIZE_MIN = 10
REPLY_PAGE_SIZE_MAX = 20

REPLY_BATCH_MAX = 5


REPLY_APP_PARAMS: dict[str, Any] = {"plat": 2, "mobi_app": "android", "platform": "android"}


def _page_size(value: Any, default: int) -> int:

    size = parse_int(value)
    if size <= 0:
        return default
    return max(COMMENT_PAGE_SIZE_MIN, min(COMMENT_PAGE_SIZE_MAX, size))


def _reply_page_size(value: Any) -> int:

    size = parse_int(value)
    if size <= 0:
        return REPLY_PAGE_SIZE
    return max(REPLY_PAGE_SIZE_MIN, min(REPLY_PAGE_SIZE_MAX, size))


_REPLY_COUNT_KEYS = ("reply_count", "total_reply", "total_replies", "all_reply")


def _total_replies(cursor: dict[str, Any]) -> int:
    for key in _REPLY_COUNT_KEYS:
        if key in cursor:
            return parse_int(cursor.get(key))
    return 0


def _user(member: dict[str, Any] | None, *, secret: str = "") -> dict[str, Any]:
    member = member or {}
    return {
        "mid": parse_int(member.get("mid")),
        "name": member.get("uname") or "",
        "avatar": img(member.get("avatar"), secret),
        "level": parse_int((member.get("level_info") or {}).get("current_level")),
        "vip": bool((member.get("vip") or {}).get("vipStatus")),
    }


def _pictures(content: dict[str, Any], *, secret: str = "") -> list[dict[str, Any]]:
    candidates: list[Any] = []
    for key in ("pictures", "picture"):
        value = content.get(key)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except TypeError, ValueError:
                value = []
        if isinstance(value, dict):
            value = [value]
        if isinstance(value, list):
            candidates.extend(value)
    for node in content.get("rich_text_nodes") or []:
        if not isinstance(node, dict):
            continue
        node_type = str(node.get("type") or node.get("node_type") or "").lower()
        attrs = node.get("attrs") or node.get("attribute") or {}
        if not isinstance(attrs, dict):
            attrs = {}
        if "image" in node_type or "picture" in node_type or any(key in node for key in ("url", "img_src", "src")):
            candidates.append({**attrs, **node})
    out = []
    seen: set[str] = set()
    for pic in candidates:
        if not isinstance(pic, dict):
            continue
        src = img(pic.get("img_src") or pic.get("url") or pic.get("src") or pic.get("image_url"), secret)
        if not src or src in seen:
            continue
        seen.add(src)
        out.append(
            {
                "url": src,
                "width": parse_int(pic.get("img_width") or pic.get("width")),
                "height": parse_int(pic.get("img_height") or pic.get("height")),
            }
        )
    return out


def parse_comment(item: dict[str, Any], *, is_top: bool = False, secret: str = "") -> dict[str, Any]:
    content = item.get("content") or {}
    text = strip_html(content.get("message"))
    jump = content.get("jump_url") or {}
    mention_url = next((u for u in jump if str(u).startswith("http")), None) if isinstance(jump, dict) else None
    if mention_url and text.endswith("..."):
        text = text + "\n" + mention_url
    replies = [parse_comment(r, secret=secret) for r in (item.get("replies") or [])[:3]]
    return {
        "id": str(item.get("rpid_str") or item.get("rpid") or ""),
        "rootId": parse_int(item.get("root")),
        "parentId": parse_int(item.get("parent")),
        "oid": parse_int(item.get("oid")),
        "user": _user(item.get("member"), secret=secret),
        "content": text,
        "likes": parse_int(item.get("like")),
        "ctime": parse_int(item.get("ctime")),
        "replyCount": parse_int(item.get("rcount")),
        "isTop": bool(is_top or item.get("isTop")),
        "isUpLiked": bool((item.get("up_action") or {}).get("like")),
        "pictures": _pictures(content, secret=secret),
        "replies": replies,
        "location": (item.get("reply_control") or {}).get("location") or "",
    }


async def get_comments(
    client: BiliClient,
    aid: int,
    *,
    sort: str = "hot",
    offset: str = "",
    ps: int = COMMENT_PAGE_SIZE,
) -> dict[str, Any]:
    mode = 2 if sort == "new" else 3
    page_size = _page_size(ps, COMMENT_PAGE_SIZE)
    cursor_in = parse_int(offset) if offset else 0
    payload = await client.get_json(
        COMMENT_MAIN_URL,
        params={
            "oid": aid,
            "type": 1,
            "mode": mode,
            "next": cursor_in,
            "plat": 2,
            "mobi_app": "android",
            "platform": "android",
            "ps": page_size,
        },
        extra_headers={"User-Agent": MOBILE_UA},
        what="评论",
    )
    data = payload.get("data") or {}
    if not data:
        raise NotFoundError("评论区不可用")
    cursor = data.get("cursor") or {}
    replies = data.get("replies") or []
    top_replies = data.get("top_replies") or []
    items: list[dict[str, Any]] = []
    if not cursor_in:
        for top in top_replies:
            items.append(parse_comment(top, is_top=True, secret=client.settings.secret_key))
    for reply in replies:
        items.append(parse_comment(reply, secret=client.settings.secret_key))
    next_cursor = parse_int(cursor.get("next"))
    is_end = bool(cursor.get("is_end")) or next_cursor <= 0
    total = parse_int(cursor.get("all_count"))

    visible_comments = [*top_replies, *replies] if not cursor_in else replies
    unique_visible_comments = []
    seen_comment_ids: set[str] = set()
    for comment in visible_comments:
        comment_id = str(comment.get("rpid_str") or comment.get("rpid") or "")
        if comment_id and comment_id in seen_comment_ids:
            continue
        if comment_id:
            seen_comment_ids.add(comment_id)
        unique_visible_comments.append(comment)
    visible_nested_count = sum(
        max(parse_int(comment.get("rcount")), len(comment.get("replies") or [])) for comment in unique_visible_comments
    )
    visible_count = len(unique_visible_comments) + max(_total_replies(cursor), visible_nested_count)
    truncated_first_page = not cursor_in and total > visible_count
    limited = bool(not client.logged_in and is_end and truncated_first_page)
    return {
        "items": items,
        "next": "" if is_end else str(next_cursor),
        "isEnd": is_end,
        "hasMore": not is_end,
        "pageSize": page_size,
        "mode": "new" if mode == 2 else "hot",
        "total": total,
        "totalReplies": _total_replies(cursor),
        "limited": limited,
    }


async def get_replies(
    client: BiliClient,
    aid: int,
    root: int,
    page: int = 1,
    *,
    ps: int = REPLY_PAGE_SIZE,
    pages: int = 1,
) -> dict[str, Any]:

    page = max(1, parse_int(page, 1))
    size = _reply_page_size(ps)
    batch = parse_int(pages, 1)
    batch = max(1, min(batch, REPLY_BATCH_MAX))
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    total = 0
    size_eff = size
    total_pages = 1
    fetched = 0
    is_end = False
    for offset in range(batch):
        current = page + offset
        payload = await client.get_json(
            REPLY_URL,
            params={
                "type": 1,
                "oid": aid,
                "root": root,
                "pn": current,
                "ps": size,
                "web_location": 333.788,
                **REPLY_APP_PARAMS,
            },
            extra_headers={"User-Agent": MOBILE_UA},
            what="评论回复",
        )
        fetched += 1
        data = payload.get("data") or {}
        page_info = data.get("page") or {}
        replies = data.get("replies") or []
        total = max(total, parse_int(page_info.get("count")))

        reported = parse_int(page_info.get("size"))
        if reported > 0:
            size_eff = min(reported, REPLY_PAGE_SIZE_MAX)
        total_pages = max(1, (total + size_eff - 1) // size_eff)
        if not replies:
            is_end = True
            break
        for reply in replies:
            item = parse_comment(reply, secret=client.settings.secret_key)
            key = item["id"]
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            items.append(item)
        if current >= total_pages:
            is_end = True
            break
    if not is_end and total and len(items) >= total:
        is_end = True
    return {
        "items": items,
        "page": page,
        "pageSize": size_eff,
        "pagesFetched": fetched,
        "nextPage": 0 if is_end else page + fetched,
        "totalPages": total_pages,
        "isEnd": is_end,
        "hasMore": not is_end,
        "total": total,
    }
