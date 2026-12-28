from __future__ import annotations

import asyncio
import json
import math
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..config import Settings
from ..media_token import bilibili_media_proxied, subtitle_filename
from ..store import Store
from ..url_security import validate_remote_url
from .client import BiliClient, av2bv, bv2av, dm_img_params, parse_int
from .errors import BiliError, LoginRequiredError, NotFoundError, RiskControlError, UpstreamError
from .parsers import (
    TITLE_PLACEHOLDERS,
    https,
    img,
    owner_of,
    stat_of,
    strip_html,
    video_item_from_archive,
)

QUALITY_LABELS = {
    127: "8K 超高清",
    126: "杜比视界",
    125: "HDR 真彩",
    120: "4K 超清",
    116: "1080P60",
    112: "1080P+",
    80: "1080P 高清",
    74: "720P60",
    64: "720P 高清",
    32: "480P 清晰",
    16: "360P 流畅",
    6: "240P 极速",
}
AUDIO_LABELS = {
    30216: "64K",
    30232: "132K",
    30280: "192K",
    30250: "杜比全景声",
    30255: "杜比全景声",
    30251: "Hi-Res 无损",
}
VIEW_URL = "https://api.bilibili.com/x/web-interface/wbi/view"


VIEW_LEGACY_URL = "https://api.bilibili.com/x/web-interface/view"
VIEW_DETAIL_URL = "https://api.bilibili.com/x/web-interface/wbi/view/detail"
PLAYURL_URL = "https://api.bilibili.com/x/player/wbi/playurl"


PLAYURL_LEGACY_URL = "https://api.bilibili.com/x/player/playurl"
PGC_PLAYURL_URL = "https://api.bilibili.com/pgc/player/web/v2/playurl"
BANGUMI_EP_RE = re.compile(r"/bangumi/play/(ep\d+)")

HTML5_QUALITY = 64
HTML5_QUALITY_LOGGED_IN = 80
TAG_URL = "https://api.bilibili.com/x/web-interface/view/detail/tag"
RELATED_URL = "https://api.bilibili.com/x/web-interface/archive/related"
PAGELIST_URL = "https://api.bilibili.com/x/player/pagelist"
SUBTITLE_URL = "https://api.bilibili.com/x/player/wbi/v2"
VIDEOSHOT_URL = "https://api.bilibili.com/x/player/videoshot"
SPONSOR_URL = "https://bsb.wuyuan.dev/api/skipSegments"
SPONSOR_SERVER = SPONSOR_URL
SPONSOR_CATEGORIES = (
    "sponsor",
    "selfpromo",
    "interaction",
    "intro",
    "outro",
    "preview",
    "filler",
    "music_offtopic",
    "poi_highlight",
    "exclusive_access",
    "chapter",
)
DEFAULT_SPONSOR_CATEGORIES = SPONSOR_CATEGORIES
SPONSOR_API_CATEGORIES = tuple(category for category in SPONSOR_CATEGORIES if category != "chapter")


def _pick_reps(videos: list[dict[str, Any]]) -> list[dict[str, Any]]:

    by_id: dict[int, dict[str, Any]] = {}
    for rep in videos:
        qn = parse_int(rep.get("id"))
        codec = (rep.get("codecs") or "").lower()
        codecid = parse_int(rep.get("codecid"))
        priority = 0
        if codec.startswith("avc") or codecid == 7:
            priority = 3
        elif codec.startswith("hev") or codec.startswith("hvc") or codecid == 12:
            priority = 2
        elif codec.startswith("av01") or codecid == 13:
            priority = 1
        current = by_id.get(qn)
        if current is None or priority > current["_priority"]:
            item = dict(rep)
            item["_priority"] = priority
            by_id[qn] = item
    reps = list(by_id.values())
    reps.sort(key=lambda r: (parse_int(r.get("height")), parse_int(r.get("id"))), reverse=True)
    return reps


def _range_tuple(segment: dict[str, Any] | None) -> tuple[int, int]:
    seg = segment or {}
    init = str(seg.get("Initialization") or seg.get("initialization") or "0-0")
    index = str(seg.get("indexRange") or seg.get("index_range") or "0-0")

    def split(text: str) -> tuple[int, int]:
        try:
            a, b = text.split("-")[:2]
            return int(a), int(b)
        except ValueError, AttributeError:
            return 0, 0

    return split(init), split(index)


def _stream_entry(item: dict[str, Any], kind: str, secret: str, duration: int = 0) -> dict[str, Any]:
    segments = item.get("SegmentBase") or {}
    init, index = _range_tuple(segments)
    urls = [item.get("base_url") or item.get("baseUrl") or ""]
    urls += list(item.get("backup_url") or item.get("backupUrl") or [])
    urls = [u for u in urls if u and "mcdn.bilivideo" not in u and "mountaintoys" not in u] or urls[:1]
    url = urls[0] if urls else ""
    qn = parse_int(item.get("id"))
    entry = {
        "id": qn,
        "url": bilibili_media_proxied(url, secret),
        "rawUrl": url,
        "backupUrls": [bilibili_media_proxied(u, secret) for u in urls[1:]],
        "rawBackupUrls": urls[1:],
        "codecs": item.get("codecs") or "",
        "codecid": parse_int(item.get("codecid")),
        "bandwidth": parse_int(item.get("bandwidth")),
        "width": parse_int(item.get("width")),
        "height": parse_int(item.get("height")),
        "fps": _fps(item.get("frameRate") or item.get("frame_rate")),
        "initRange": f"{init[0]}-{init[1]}",
        "indexRange": f"{index[0]}-{index[1]}",
        "label": QUALITY_LABELS.get(qn, f"{qn}P") if kind == "video" else AUDIO_LABELS.get(qn, f"{qn}"),
    }

    if duration > 0 and entry["bandwidth"]:
        entry["size"] = int(entry["bandwidth"] * duration / 8)
    if kind == "audio":
        entry["label"] = AUDIO_LABELS.get(qn, f"{qn // 1000}K")
        entry["lang"] = "und"
    return entry


def _fps(value: Any) -> int:
    text = str(value or "")
    if "/" in text:
        try:
            a, b = text.split("/")[:2]
            return round(float(a) / float(b))
        except ValueError, ZeroDivisionError:
            return 0
    try:
        return round(float(text))
    except TypeError, ValueError:
        return 0


def parse_bvid(value: str) -> str:
    text = value.strip()
    match = re.search(r"(BV[0-9A-Za-z]{10})", text)
    if match:
        return match.group(1)
    match = re.search(r"av(\d+)", text, re.I)
    if match:
        return av2bv(int(match.group(1)))
    raise ValueError("无法识别的视频 ID")


def page_from_url(url: str) -> int:
    try:
        query = parse_qs(urlparse(url).query)
        return max(1, int((query.get("p") or ["1"])[0]))
    except ValueError, TypeError:
        return 1


def bangumi_ep_id(data: dict[str, Any]) -> int:

    match = BANGUMI_EP_RE.search(str(data.get("redirect_url") or ""))
    return parse_int(match.group(1)[2:]) if match else 0


async def fetch_view(client: BiliClient, bvid: str, what: str = "视频信息") -> dict[str, Any]:

    errors: list[BiliError] = []
    try:
        payload = await client.get_json(VIEW_URL, params={"bvid": bvid}, wbi=True, what=what)
        data = payload.get("data") or {}
        if data:
            return data
        errors.append(UpstreamError(f"{what}: 接口返回空数据"))
    except BiliError as exc:
        errors.append(exc)
    try:
        payload = await client.get_json(VIEW_LEGACY_URL, params={"bvid": bvid}, what=what)
        data = payload.get("data") or {}
        if data:
            return data
    except BiliError as exc:
        errors.append(exc)
    try:
        payload = await client.get_json(VIEW_DETAIL_URL, params={"bvid": bvid}, wbi=True, what=what)
        data = payload.get("data") or {}
        data = data.get("View") or data.get("view") or data
        if data:
            return data
    except BiliError as exc:
        errors.append(exc)
    raise errors[0] if errors else NotFoundError("视频不存在")


async def get_view(client: BiliClient, bvid: str, page: int = 1) -> dict[str, Any]:
    data = await fetch_view(client, bvid)
    pages = data.get("pages") or []
    if page < 1 or page > max(1, len(pages)):
        page = 1
    return data


async def get_time_tag(client: BiliClient, bvid: str) -> list[str]:
    try:
        payload = await client.get_json(TAG_URL, params={"bvid": bvid}, what="视频标签")
        return [t.get("tag_name", "") for t in payload.get("data") or [] if t.get("tag_name")]
    except Exception:
        return []


async def get_related(client: BiliClient, bvid: str) -> list[dict[str, Any]]:
    try:
        payload = await client.get_json(RELATED_URL, params={"bvid": bvid}, what="相关推荐")
    except Exception:
        return []
    return [video_item_from_archive(item, secret=client.settings.secret_key) for item in payload.get("data") or []]


async def get_pages(client: BiliClient, bvid: str) -> list[dict[str, Any]]:
    payload = await client.get_json(PAGELIST_URL, params={"bvid": bvid}, what="分P列表")
    return [
        {
            "cid": parse_int(p.get("cid")),
            "page": parse_int(p.get("page")),
            "part": strip_html(p.get("part")),
            "duration": parse_int(p.get("duration")),
            "width": parse_int(p.get("dimension", {}).get("width") if isinstance(p.get("dimension"), dict) else 0),
            "height": parse_int(p.get("dimension", {}).get("height") if isinstance(p.get("dimension"), dict) else 0),
        }
        for p in payload.get("data") or []
    ]


async def get_detail(client: BiliClient, settings: Settings, bvid: str, page: int = 1) -> dict[str, Any]:
    data = await get_view(client, bvid, page)
    pages_raw = data.get("pages") or []
    page_index = max(1, min(page, len(pages_raw) or 1))
    current = pages_raw[page_index - 1] if pages_raw else {}
    tags, related = await asyncio.gather(get_time_tag(client, bvid), get_related(client, bvid))
    season_raw = data.get("ugc_season") or None
    season = None
    if season_raw:
        season = {
            "id": parse_int(season_raw.get("id")),
            "title": strip_html(season_raw.get("title")),
            "cover": img(season_raw.get("cover"), settings.secret_key),
            "epCount": parse_int(season_raw.get("ep_count") or season_raw.get("total")),
            "mid": parse_int(season_raw.get("mid") or (data.get("owner") or {}).get("mid")),
        }
    staff = [
        {
            "mid": parse_int(s.get("mid")),
            "name": s.get("name") or "",
            "title": s.get("title") or "",
            "avatar": img(s.get("face"), settings.secret_key),
        }
        for s in data.get("staff") or []
    ]
    owner = owner_of(data.get("owner"), secret=settings.secret_key)
    ep_id = bangumi_ep_id(data)
    title = strip_html(data.get("title"))
    if len(pages_raw) > 1 and current.get("part"):
        title = f"P{current.get('page')} {strip_html(current.get('part'))} · {title}"
    return {
        "bvid": data.get("bvid"),
        "aid": parse_int(data.get("aid")),
        "cid": parse_int(current.get("cid") or data.get("cid")),
        "page": page_index,
        "title": title,
        "titleMissing": strip_html(data.get("title")).strip() in TITLE_PLACEHOLDERS,
        "originalTitle": strip_html(data.get("title")),
        "cover": img(data.get("pic"), settings.secret_key),
        "desc": data.get("desc") or "",
        "duration": parse_int(current.get("duration") or data.get("duration")),
        "pubdate": parse_int(data.get("pubdate")),
        "ctime": parse_int(data.get("ctime")),
        "owner": owner,
        "stat": stat_of(data.get("stat")),
        "pages": [
            {
                "cid": parse_int(p.get("cid")),
                "page": parse_int(p.get("page")),
                "part": strip_html(p.get("part")),
                "duration": parse_int(p.get("duration")),
            }
            for p in pages_raw
        ],
        "tags": tags,
        "related": related,
        "season": season,
        "staff": staff,
        "tname": data.get("tname") or "",
        "copyright": parse_int(data.get("copyright")),
        "isPaid": bool(parse_int(data.get("is_paid")) or parse_int((data.get("rights") or {}).get("pay"))),
        "isUpowerExclusive": bool(parse_int(data.get("is_upower_exclusive"))),
        "bangumi": bool(ep_id),
        "epId": ep_id,
        "dimension": current.get("dimension") or data.get("dimension") or {},
        "isFavorite": False,
    }


def _dash_play(
    dash: dict[str, Any],
    settings: Settings,
    client: BiliClient,
    *,
    accept: list[Any] | None = None,
    is_preview: bool = False,
) -> dict[str, Any]:

    videos = _pick_reps(list(dash.get("video") or []))
    audios = list(dash.get("audio") or [])
    dolby = list((dash.get("dolby") or {}).get("audio") or [])
    flac = list((dash.get("flac") or {}).get("audio") or [])
    duration = parse_int(dash.get("duration"))

    clean_videos: list[dict[str, Any]] = []
    for rep in videos:
        clean_videos.append(_stream_entry(rep, "video", settings.secret_key, duration))
    clean_audios: list[dict[str, Any]] = []
    for rep in audios + dolby + flac:
        clean_audios.append(_stream_entry(rep, "audio", settings.secret_key, duration))

    best: dict[int, dict[str, Any]] = {}
    for entry in clean_audios:
        qn_id = entry["id"]
        if qn_id not in best or entry["bandwidth"] > best[qn_id]["bandwidth"]:
            best[qn_id] = entry
    clean_audios = sorted(best.values(), key=lambda e: e["bandwidth"], reverse=True)

    return {
        "dash": True,
        "duration": duration,
        "qualities": clean_videos,
        "audios": clean_audios,
        "durl": [],
        "isPreview": is_preview,
        "acceptQuality": [parse_int(x) for x in (accept or []) if str(x).isdigit()],
        "isLogin": client.logged_in,
        "videoCodecs": [q["codecs"] for q in clean_videos],
        "qualityLabel": QUALITY_LABELS.get(
            parse_int(dash.get("video") and (dash.get("video") or [{}])[0].get("id")), ""
        ),
    }


def _durl_play(
    items: list[dict[str, Any]],
    settings: Settings,
    client: BiliClient,
    *,
    accept: list[Any] | None = None,
    is_preview: bool = False,
    duration: int = 0,
    quality: Any = 0,
    fmt: str = "",
) -> dict[str, Any]:

    return {
        "dash": False,
        "duration": duration,
        "qualities": [],
        "audios": [],
        "durl": [
            {
                "url": bilibili_media_proxied(item.get("url"), settings.secret_key),
                "rawUrl": item.get("url"),
                "length": parse_int(item.get("length")),
                "size": parse_int(item.get("size")),
                "backupUrls": [bilibili_media_proxied(u, settings.secret_key) for u in (item.get("backup_url") or [])],
                "rawBackupUrls": [str(u) for u in (item.get("backup_url") or []) if str(u or "").strip()],
                "quality": parse_int(item.get("quality") or quality),
            }
            for item in items
        ],
        "isPreview": is_preview,
        "acceptQuality": [parse_int(x) for x in (accept or []) if str(x).isdigit()],
        "isLogin": client.logged_in,
        "format": fmt,
    }


PROGRESSIVE_LABELS = {
    127: "超高清 8K",
    126: "杜比视界",
    125: "HDR 真彩",
    120: "超清 4K",
    116: "高帧率 1080P60",
    112: "高码率 1080P+",
    80: "高清 1080P",
    74: "高帧率 720P60",
    64: "高清 720P",
    32: "清晰 480P",
    16: "流畅 360P",
    6: "极速 240P",
}


def quality_desc(quality: int, accept_quality: list[Any] | None = None, accept_desc: list[Any] | None = None) -> str:

    qualities = [parse_int(q) for q in (accept_quality or [])]
    descriptions = [str(d) for d in (accept_desc or [])]
    if quality in qualities:
        index = qualities.index(quality)
        if index < len(descriptions) and descriptions[index]:
            return descriptions[index]
    return PROGRESSIVE_LABELS.get(quality, f"{quality}P" if quality else "")


def expires_hint(raw_url: str) -> str:

    try:
        query = parse_qs(urlparse(raw_url or "").query)
        deadline = parse_int((query.get("deadline") or ["0"])[0])
    except TypeError, ValueError:
        return ""
    if deadline <= 0:
        return ""
    remaining = deadline - int(time.time())
    if remaining <= 0:
        return "链接可能已过期，请重新获取"
    minutes = max(1, remaining // 60)
    return f"链接约 {minutes} 分钟内有效"


def _progressive_entry(
    item: dict[str, Any],
    meta: dict[str, Any],
    settings: Settings,
    client: BiliClient,
    *,
    source: str,
    is_preview: bool,
) -> dict[str, Any]:
    quality = parse_int(item.get("quality") or meta.get("quality"))
    raw = item.get("url") or ""
    return {
        "url": bilibili_media_proxied(raw, settings.secret_key),
        "rawUrl": raw,
        "backupUrls": [bilibili_media_proxied(u, settings.secret_key) for u in (item.get("backup_url") or [])],
        "rawBackupUrls": [str(u) for u in (item.get("backup_url") or []) if str(u or "").strip()],
        "quality": quality,
        "desc": quality_desc(quality, meta.get("accept_quality"), meta.get("accept_description")) or f"{quality}P",
        "format": meta.get("format") or "",
        "size": parse_int(item.get("size")),
        "length": parse_int(item.get("length")),
        "source": source,
        "isPreview": is_preview,
        "expiresHint": expires_hint(raw),
        "isLogin": client.logged_in,
    }


async def get_progressive(
    client: BiliClient,
    settings: Settings,
    bvid: str,
    cid: int,
    *,
    qn: int | None = None,
    ep_id: int = 0,
) -> dict[str, Any]:

    preferred = qn or (HTML5_QUALITY_LOGGED_IN if client.logged_in else HTML5_QUALITY)
    errors: list[BiliError] = []
    for wanted in dict.fromkeys((preferred, HTML5_QUALITY)):
        try:
            payload = await client.get_json(
                PLAYURL_LEGACY_URL,
                params={
                    "avid": bv2av(bvid),
                    "bvid": bvid,
                    "cid": cid,
                    "qn": wanted,
                    "fnver": 0,
                    "fnval": 1,
                    "fourk": 1,
                    "platform": "html5",
                    "high_quality": 1,
                },
                what="直链播放地址",
            )
        except BiliError as exc:
            errors.append(exc)
            continue
        data = payload.get("data") or {}
        durl = data.get("durl") or []
        if not durl:
            errors.append(UpstreamError("该视频没有可直链播放的 mp4（可能需要登录或大会员）", code=-10403))
            continue
        return _progressive_entry(
            durl[0], data, settings, client, source="html5", is_preview=bool(data.get("is_preview"))
        )

    if not ep_id:
        try:
            view = await fetch_view(client, bvid)
            ep_id = bangumi_ep_id(view)
        except BiliError:
            ep_id = 0
    if ep_id:
        try:
            payload = await client.get_json(
                PGC_PLAYURL_URL,
                params={
                    "avid": bv2av(bvid) if bvid.startswith("BV") else 0,
                    "bvid": bvid,
                    "cid": cid,
                    "ep_id": ep_id,
                    "qn": preferred,
                    "fnver": 0,
                    "fnval": 4048,
                    "fourk": 1,
                },
                what="番剧播放地址",
            )
            result = payload.get("result") or {}
            video_info = result.get("video_info") or {}
            durl = video_info.get("durl") or []
            preview = bool(parse_int(video_info.get("is_preview")) or result.get("is_preview"))
            if not preview:
                preview = str((result.get("play_check") or {}).get("play_detail") or "").upper() == "PLAY_PREVIEW"
            if durl:
                return _progressive_entry(durl[0], video_info, settings, client, source="pgc", is_preview=preview)
            errors.append(UpstreamError("该番剧暂无可直链播放的 mp4（可能需要大会员）", code=-10403))
        except BiliError as exc:
            errors.append(exc)
    raise UpstreamError("该视频没有可直链播放的 mp4（可能需要登录或大会员）", code=-10403)


async def _playurl_ugc(
    client: BiliClient,
    settings: Settings,
    bvid: str,
    cid: int,
    *,
    qn: int,
    lean: bool = False,
) -> dict[str, Any]:

    params: dict[str, Any] = {
        "avid": bv2av(bvid),
        "bvid": bvid,
        "cid": cid,
        "qn": qn,
        "fnver": 0,
        "fnval": 4048,
        "fourk": 1,
    }
    if not lean:
        params["web_location"] = 1315873
        params.update(dm_img_params())
    if not client.logged_in:
        params["try_look"] = 1
    payload = await client.get_json(
        PLAYURL_LEGACY_URL if lean else PLAYURL_URL,
        params=params,
        wbi=not lean,
        what="播放地址",
    )
    data = payload.get("data") or {}
    dash = data.get("dash") or {}
    source = "ugc-lean" if lean else "ugc"
    accept = data.get("accept_quality") or []
    is_preview = bool(data.get("is_preview"))
    if dash.get("video"):
        return {**_dash_play(dash, settings, client, accept=accept, is_preview=is_preview), "source": source}
    durl = data.get("durl") or []
    if durl:
        return {
            **_durl_play(
                durl,
                settings,
                client,
                accept=accept,
                is_preview=is_preview,
                duration=parse_int(data.get("timelength")) // 1000,
                quality=data.get("quality"),
                fmt=data.get("format") or "",
            ),
            "source": source,
        }
    if data.get("v_voucher"):
        raise RiskControlError()
    raise UpstreamError("没有可用的播放地址（可能需要大会员或登录）", code=-10403)


async def _playurl_html5(
    client: BiliClient,
    settings: Settings,
    bvid: str,
    cid: int,
    *,
    qn: int,
) -> dict[str, Any]:

    payload = await client.get_json(
        PLAYURL_LEGACY_URL,
        params={
            "avid": bv2av(bvid),
            "bvid": bvid,
            "cid": cid,
            "qn": min(qn, HTML5_QUALITY),
            "fnver": 0,
            "fnval": 0,
            "fourk": 1,
            "platform": "html5",
            "high_quality": 1,
        },
        what="播放地址",
    )
    data = payload.get("data") or {}
    durl = data.get("durl") or []
    if not durl:
        raise UpstreamError("没有可用的播放地址（可能需要大会员或登录）", code=-10403)
    return {
        **_durl_play(
            durl,
            settings,
            client,
            accept=data.get("accept_quality") or [],
            is_preview=bool(data.get("is_preview")),
            duration=parse_int(data.get("timelength")) // 1000,
            quality=data.get("quality"),
            fmt=data.get("format") or "",
        ),
        "source": "html5",
    }


async def _playurl_pgc(
    client: BiliClient,
    settings: Settings,
    bvid: str,
    cid: int,
    *,
    qn: int,
    ep_id: int = 0,
) -> dict[str, Any]:

    params: dict[str, Any] = {
        "avid": bv2av(bvid) if bvid.startswith("BV") else 0,
        "bvid": bvid,
        "cid": cid,
        "qn": qn,
        "fnver": 0,
        "fnval": 4048,
        "fourk": 1,
    }
    if ep_id:
        params["ep_id"] = ep_id
    payload = await client.get_json(PGC_PLAYURL_URL, params=params, what="番剧播放地址")
    result = payload.get("result") or {}
    video_info = result.get("video_info") or {}
    dash = video_info.get("dash") or {}
    preview = bool(parse_int(video_info.get("is_preview")) or result.get("is_preview"))
    accept = video_info.get("accept_quality") or []
    extra = {"source": "pgc", "bangumi": True, "epId": ep_id}
    if dash.get("video"):
        return {**_dash_play(dash, settings, client, accept=accept, is_preview=preview), **extra}
    durl = video_info.get("durl") or []
    if durl:
        duration = parse_int(video_info.get("timelength")) // 1000
        if not duration:
            duration = parse_int((durl[0] or {}).get("length")) // 1000
        return {
            **_durl_play(
                durl,
                settings,
                client,
                accept=accept,
                is_preview=preview,
                duration=duration,
                quality=video_info.get("quality"),
                fmt=video_info.get("format") or "",
            ),
            **extra,
        }
    raise UpstreamError("该番剧暂无可播放的视频流（可能需要大会员）")


def _playurl_failure(errors: list[BiliError], view: dict[str, Any]) -> BiliError:

    rights = (view.get("rights") or {}) if view else {}
    paid = bool(view) and bool(
        bangumi_ep_id(view)
        or parse_int(view.get("is_paid"))
        or parse_int(rights.get("pay"))
        or parse_int(rights.get("ugc_pay"))
    )
    if paid:
        return UpstreamError("该视频为付费/大会员专享内容，登录有权限的账号后可播放", code=-10403)
    for wanted in (RiskControlError, LoginRequiredError):
        for error in errors:
            if isinstance(error, wanted):
                return error
    return errors[0] if errors else UpstreamError("没有可用的播放地址")


async def get_playurl(
    client: BiliClient,
    settings: Settings,
    bvid: str,
    cid: int,
    *,
    qn: int | None = None,
    bangumi: bool = False,
    ep_id: int = 0,
) -> dict[str, Any]:

    qn = qn or settings.default_quality
    errors: list[BiliError] = []
    view: dict[str, Any] = {}
    if bangumi:
        try:
            return await _playurl_pgc(client, settings, bvid, cid, qn=qn, ep_id=ep_id)
        except BiliError as exc:
            errors.append(exc)
    try:
        return await _playurl_ugc(client, settings, bvid, cid, qn=qn)
    except BiliError as exc:
        errors.append(exc)
    try:
        view = await fetch_view(client, bvid)
    except BiliError as exc:
        errors.append(exc)
    try:
        return await _playurl_ugc(client, settings, bvid, cid, qn=qn, lean=True)
    except BiliError as exc:
        errors.append(exc)
    try:
        return await _playurl_html5(client, settings, bvid, cid, qn=qn)
    except BiliError as exc:
        errors.append(exc)
    raise _playurl_failure(errors, view)


async def get_videoshot(client: BiliClient, bvid: str) -> dict[str, Any]:
    try:
        payload = await client.get_json(VIDEOSHOT_URL, params={"index": 1, "bvid": bvid}, what="视频缩略图")
    except Exception:
        return {}
    data = payload.get("data") or {}
    images = [img(u, client.settings.secret_key) for u in data.get("image") or []]
    index = [parse_int(i) for i in data.get("index") or []]
    if not images or not index:
        return {}
    return {
        "images": images,
        "index": index,
        "xLen": parse_int(data.get("img_x_len")) or 10,
        "yLen": parse_int(data.get("img_y_len")) or 10,
        "width": parse_int(data.get("img_x_size")),
        "height": parse_int(data.get("img_y_size")),
    }


def bcc_to_srt(body: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for idx, item in enumerate(body, 1):
        start = float(item.get("from") or 0)
        end = float(item.get("to") or start)
        lines.append(str(idx))
        lines.append(f"{_srt_ts(start)} --> {_srt_ts(end)}")
        lines.append(str(item.get("content") or "").strip())
        lines.append("")
    return "\n".join(lines)


def _srt_ts(seconds: float) -> str:
    ms = round(seconds * 1000)
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


async def get_subtitles(
    client: BiliClient, settings: Settings, store: Store, bvid: str, cid: int, aid: int
) -> list[dict[str, Any]]:
    if not client.logged_in:
        return []
    try:
        payload = await client.get_json(
            SUBTITLE_URL,
            params={"aid": aid, "cid": cid, "isGaiaAvoided": "false", "web_location": 1315873, **dm_img_params()},
            wbi=True,
            what="字幕列表",
            allow_login_required=True,
        )
    except Exception:
        return []
    subtitles = ((payload.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
    out: list[dict[str, Any]] = []
    for item in subtitles:
        raw_url = https(item.get("subtitle_url"))
        if not raw_url:
            continue
        lan = (item.get("lan") or "zh").replace("ai-", "")
        cache_key = f"subtitle:{bvid}:{cid}:{lan}"
        cached = store.get(cache_key)
        srt = cached.get("srt") if isinstance(cached, dict) else None
        if not srt:
            try:
                body = json.loads(await client.fetch_bytes(raw_url, referer=f"https://www.bilibili.com/video/{bvid}"))
                srt = bcc_to_srt(body.get("body") or [])
                store.set(cache_key, {"srt": srt, "lan": lan, "lanDoc": item.get("lan_doc")})
                path = Path(settings.subtitle_dir) / subtitle_filename(bvid, lan)
                path.write_text(srt, encoding="utf-8")
            except Exception:
                continue
        out.append(
            {
                "lan": lan,
                "lanDoc": item.get("lan_doc") or lan,
                "aiGenerated": parse_int(item.get("ai_status")) != 0,
                "url": f"/api/video/{bvid}/subtitle/{lan}.srt",
                "source": "bilibili",
            }
        )
    return out


async def get_sponsor_segments(
    client: BiliClient,
    bvid: str,
    *,
    servers: list[str] | None = None,
    categories: list[str] | tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    configured_servers = [SPONSOR_URL] if servers is None else servers
    endpoints = [str(url).strip().rstrip("/") for url in configured_servers if str(url).strip()][:10]
    if not endpoints:
        return []
    requested_categories = list(dict.fromkeys(categories if categories is not None else DEFAULT_SPONSOR_CATEGORIES))
    if not requested_categories:
        return []
    allowed_categories = set(requested_categories)

    async def fetch_from_servers() -> list[dict[str, Any]]:
        for endpoint in endpoints:
            server_categories = requested_categories
            if endpoint.casefold() == SPONSOR_URL.casefold():
                server_categories = [
                    category for category in requested_categories if category in SPONSOR_API_CATEGORIES
                ]
            if not server_categories:
                continue
            try:
                await validate_remote_url(endpoint)
                payload = await asyncio.wait_for(
                    client.get_external_json(
                        endpoint,
                        params={
                            "videoID": bvid,
                            "categories": json.dumps(server_categories, separators=(",", ":")),
                        },
                        what="标记服务",
                    ),
                    timeout=4.0,
                )
            except Exception:
                continue
            if not isinstance(payload, list):
                continue
            out = []
            for seg in payload[:100]:
                if not isinstance(seg, dict):
                    continue
                segment = seg.get("segment") or []
                if len(segment) != 2:
                    continue
                try:
                    start, end = float(segment[0]), float(segment[1])
                except TypeError, ValueError:
                    continue
                if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
                    continue
                category = str(seg.get("category") or "sponsor")[:80]
                if allowed_categories is not None and category not in allowed_categories:
                    continue
                out.append({"start": start, "end": end, "category": category})
            if out:
                return out
        return []

    try:
        return await asyncio.wait_for(fetch_from_servers(), timeout=8.0)
    except Exception:
        return []
