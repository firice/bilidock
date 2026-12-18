from __future__ import annotations

from typing import Any

from ..config import Settings
from ..media_token import hls_proxy_url, proxied
from .client import BiliClient, dm_img_params, parse_int
from .errors import NotFoundError, UpstreamError
from .parsers import img, live_item, strip_html

ROOM_INFO_URL = "https://api.live.bilibili.com/xlive/web-room/v1/index/getRoomBaseInfo"
PLAY_INFO_URL = "https://api.live.bilibili.com/xlive/web-room/v2/index/getRoomPlayInfo"
DANMU_INFO_URL = "https://api.live.bilibili.com/xlive/web-room/v1/index/getDanmuInfo"

DEFAULT_QN = 10000
ORIGINAL_QN = 10000
SUPER_QN = 250
LOGIN_QUALITY_NOTE = "未登录时 B 站把直播画质限制在超清（720P）。登录后可解锁原画（1080P / 高帧率）。"


def _assemble_url(node: dict[str, Any]) -> str:
    base = node.get("base_url") or ""
    info = node.get("url_info") or []
    if not base or not info:
        return ""
    mirror = info[0] or {}
    return f"{mirror.get('host', '')}{base}{mirror.get('extra', '')}"


def _first_play_url(codecs: list[dict[str, Any]], *, prefer_avc: bool = False) -> str:
    ordered = sorted(codecs, key=lambda codec: 0 if codec.get("codec_name") == "avc" else 1) if prefer_avc else codecs
    return next((url for url in map(_assemble_url, ordered) if url), "")


def _brief_desc(node: Any) -> str:

    if not isinstance(node, dict):
        return ""
    base = node.get("media_base_desc")
    brief = base.get("brief_desc") if isinstance(base, dict) else None
    desc = brief.get("desc") if isinstance(brief, dict) else None
    return str(desc).strip() if desc else ""


def _resolution_hints(playurl: dict[str, Any]) -> dict[int, str]:

    hints: dict[int, str] = {}
    for stream in playurl.get("stream") or []:
        if not isinstance(stream, dict):
            continue
        stream_brief = _brief_desc(stream)
        for fmt in stream.get("format") or []:
            if not isinstance(fmt, dict):
                continue
            format_brief = stream_brief or _brief_desc(fmt)
            for codec in fmt.get("codec") or []:
                if not isinstance(codec, dict):
                    continue
                qn = parse_int(codec.get("current_qn"), parse_int(codec.get("qn")))
                brief = format_brief or _brief_desc(codec)
                if qn > 0 and brief:
                    hints.setdefault(qn, brief)
    return hints


def _parse_qualities(playurl: dict[str, Any], g_qn_desc: list[Any], current_qn: int) -> list[dict[str, Any]]:

    hints = _resolution_hints(playurl)
    qualities: list[dict[str, Any]] = []
    seen: set[int] = set()
    for entry in g_qn_desc:
        if isinstance(entry, dict):
            qn = parse_int(entry.get("qn"))
            desc = str(entry.get("desc") or "").strip()
            brief = _brief_desc(entry) or hints.get(qn, "")
        else:
            qn = parse_int(entry)
            desc, brief = "", hints.get(qn, "")
        if qn <= 0 or qn in seen:
            continue
        seen.add(qn)
        label = f"{desc} {brief}".strip() if brief else desc
        qualities.append(
            {
                "qn": qn,
                "desc": desc,
                "label": label or f"qn {qn}",
                "current": qn == current_qn,
                "available": qn <= current_qn,
            }
        )
    qualities.sort(key=lambda quality: quality["qn"], reverse=True)
    return qualities


def _quality_note(max_qn: int, logged_in: bool, qualities: list[dict[str, Any]]) -> str:

    if logged_in or max_qn >= ORIGINAL_QN:
        return ""
    label = next((quality["label"] for quality in qualities if quality["qn"] == max_qn), "")
    if max_qn <= SUPER_QN or not label:
        return LOGIN_QUALITY_NOTE
    return f"未登录时 B 站把直播画质限制在{label}。登录后可解锁原画（1080P / 高帧率）。"


def _parse_play_info(
    playurl: dict[str, Any],
    settings: Settings,
    *,
    logged_in: bool = False,
    g_qn_desc: list[Any] | None = None,
) -> dict[str, Any]:
    hls_master = ""
    hls_ts = ""
    flv_url = ""
    current_qn = 0
    for stream in playurl.get("stream") or []:
        protocol = stream.get("protocol_name")
        for fmt in stream.get("format") or []:
            format_name = fmt.get("format_name")
            codecs = [codec for codec in fmt.get("codec") or [] if isinstance(codec, dict)]
            for codec in codecs:
                current_qn = max(current_qn, parse_int(codec.get("current_qn")))
            if protocol == "http_hls" and format_name == "fmp4":
                if not hls_master and fmt.get("master_url"):
                    hls_master = str(fmt["master_url"])
            elif protocol == "http_hls" and format_name == "ts":
                if not hls_ts:
                    hls_ts = _first_play_url(codecs)
            elif protocol == "http_stream" and format_name == "flv" and not flv_url:
                flv_url = _first_play_url(codecs, prefer_avc=True)
    current_qn = current_qn or parse_int(playurl.get("current_qn"))
    hls_url = hls_master or hls_ts
    if not hls_url and not flv_url:
        raise UpstreamError("直播间暂时没有可用的播放地址（可能未开播或需要登录）")
    desc_entries = g_qn_desc if g_qn_desc is not None else (playurl.get("g_qn_desc") or [])
    qualities = _parse_qualities(playurl, desc_entries, current_qn)
    return {
        "hlsUrl": hls_proxy_url(hls_url, settings.secret_key) if hls_url else "",
        "hlsRawUrl": hls_url,
        "flvUrl": proxied(flv_url, settings.secret_key) if flv_url else "",
        "flvRawUrl": flv_url,
        "qualities": qualities,
        "currentQn": current_qn,
        "maxQn": current_qn,
        "note": _quality_note(current_qn, logged_in, qualities),
        "format": "hls" if hls_url else "flv",
    }


async def get_room(client: BiliClient, settings: Settings, room_id: int, qn: int | None = None) -> dict[str, Any]:
    payload = await client.get_json(
        ROOM_INFO_URL,
        params={"room_ids": room_id, "req_biz": "web_room_componet"},
        referer="https://live.bilibili.com/",
        what="直播间信息",
    )
    data = payload.get("data") or {}
    rooms = data.get("by_room_ids") or {}
    room = rooms.get(str(room_id)) or (next(iter(rooms.values())) if len(rooms) == 1 else None)
    if not room:
        raise NotFoundError("直播间不存在")
    item = live_item(room, secret=settings.secret_key)

    item["description"] = strip_html(room.get("description") or "").replace(" ", " ").strip()
    item["keyframe"] = img(room.get("keyframe") or "", settings.secret_key)
    item["shortId"] = parse_int(room.get("short_id"))
    item["roomId"] = parse_int(room.get("room_id") or room_id)
    item["online"] = parse_int(room.get("online"))
    item["attention"] = parse_int(room.get("attention"))
    item["liveTime"] = room.get("live_time") or ""
    item["parentArea"] = room.get("parent_area_name") or ""
    item["play"] = None
    item["isRoundPlay"] = item["liveStatus"] == 2
    if item["liveStatus"] == 1:
        try:
            play_payload = await client.get_json(
                PLAY_INFO_URL,
                params={
                    "room_id": item["roomId"],
                    "protocol": "0,1",
                    "format": "0,1,2",
                    "codec": "0,1",
                    "qn": DEFAULT_QN if qn is None else qn,
                    "platform": "web",
                    "dm_disabled": 1,
                    "ptype": 8,
                },
                referer="https://live.bilibili.com/",
                what="直播播放地址",
            )
            playurl_info = (play_payload.get("data") or {}).get("playurl_info") or {}
            playurl = playurl_info.get("playurl") or {}
            item["play"] = _parse_play_info(
                playurl,
                settings,
                logged_in=client.logged_in,
                g_qn_desc=playurl_info.get("g_qn_desc") or playurl.get("g_qn_desc"),
            )
        except UpstreamError:
            item["play"] = None
    return item


async def get_danmu_info(client: BiliClient, room_id: int) -> dict[str, Any]:
    payload = await client.get_json(
        DANMU_INFO_URL,
        params={"type": 0, "id": room_id, **dm_img_params()},
        wbi=True,
        referer="https://live.bilibili.com/",
        what="直播弹幕服务器",
    )
    data = payload.get("data") or {}
    hosts = data.get("host_list") or []
    if not data.get("token") or not hosts:
        raise UpstreamError("无法获取直播间弹幕服务器信息")
    host = hosts[0]
    return {
        "token": data["token"],
        "host": host.get("host") or "broadcastlv.chat.bilibili.com",
        "wssPort": parse_int(host.get("wss_port")) or 443,
        "wsPort": parse_int(host.get("ws_port")) or 2244,
        "uid": 0,
        "roomId": room_id,
    }
