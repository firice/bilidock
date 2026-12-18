from __future__ import annotations

import asyncio
import contextlib
import json
import struct
import time
import zlib
from collections.abc import AsyncIterator
from typing import Any

import websockets
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from ..auth import AuthError, AuthManager, validate_origin
from ..bili import live as live_service

router = APIRouter(tags=["live"])

HEADER = struct.Struct(">IHHII")
OP_HEARTBEAT = 2
OP_HEARTBEAT_REPLY = 3
OP_MESSAGE = 5
OP_AUTH = 7
OP_AUTH_REPLY = 8


def pack_packet(op: int, body: bytes = b"") -> bytes:
    return HEADER.pack(16 + len(body), 16, 1, op, 1) + body


def decompress_body(version: int, body: bytes) -> bytes:

    if version == 2:
        try:
            return zlib.decompress(body)
        except zlib.error:
            return body
    if version == 3:
        try:
            import brotli

            return brotli.decompress(body)
        except Exception:
            try:
                return zlib.decompress(body)
            except zlib.error:
                return body
    return body


def iter_packets(data: bytes, depth: int = 0) -> AsyncIterator[tuple[int, bytes]]:

    offset = 0
    while offset + 16 <= len(data):
        total, header_len, version, op, _seq = HEADER.unpack_from(data, offset)
        if total < header_len or offset + total > len(data):
            break
        body = data[offset + header_len : offset + total]
        offset += total
        if version in (2, 3) and depth < 4:
            inner = decompress_body(version, body)
            if inner is not body:
                yield from iter_packets(inner, depth + 1)
                continue
        yield op, body


def read_varint(data: bytes, offset: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while offset < len(data):
        byte = data[offset]
        offset += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            break
        shift += 7
        if shift > 63:
            break
    return result, offset


def decode_proto_fields(data: bytes) -> list[tuple[int, int, Any]]:

    fields: list[tuple[int, int, Any]] = []
    offset = 0
    while offset < len(data):
        key, offset = read_varint(data, offset)
        field_no, wire_type = key >> 3, key & 0x07
        if field_no == 0:
            break
        if wire_type == 0:
            value, offset = read_varint(data, offset)
        elif wire_type == 1:
            value, offset = data[offset : offset + 8], offset + 8
        elif wire_type == 2:
            length, offset = read_varint(data, offset)
            value, offset = data[offset : offset + length], offset + length
        elif wire_type == 5:
            value, offset = data[offset : offset + 4], offset + 4
        else:
            break
        fields.append((field_no, wire_type, value))
    return fields


def pb_user(pb_b64: str) -> tuple[int, str]:

    try:
        import base64

        raw = base64.b64decode(pb_b64)
    except ValueError, TypeError:
        return 0, ""
    uid = 0
    uname = ""
    for field_no, wire_type, value in decode_proto_fields(raw):
        if field_no == 1 and wire_type == 0 and not uid:
            uid = int(value)
        elif field_no == 2 and wire_type == 2 and not uname and isinstance(value, bytes):
            try:
                uname = value.decode("utf-8")
            except UnicodeDecodeError:
                uname = ""
    return uid, uname


def _user_of(obj: dict[str, Any]) -> str:
    info = obj.get("info") or []
    if len(info) > 2 and isinstance(info[2], list) and len(info[2]) > 1:
        return str(info[2][1])
    data = obj.get("data") or {}
    if isinstance(data, dict):
        return str(data.get("uname") or (data.get("user_info") or {}).get("uname") or "")
    return ""


def simplify_message(obj: dict[str, Any]) -> dict[str, Any] | None:
    cmd = str(obj.get("cmd") or "")
    now_ms = int(time.time() * 1000)
    if cmd.startswith("DANMU_MSG"):
        info = obj.get("info") or []
        if len(info) < 2:
            return None
        text = str(info[1])
        color = 16777215
        try:
            color = int(info[0][3])
        except IndexError, TypeError, ValueError:
            pass
        return {"type": "danmaku", "text": text, "user": _user_of(obj), "color": color, "time": now_ms}
    if cmd == "SUPER_CHAT_MESSAGE":
        data = obj.get("data") or {}
        return {
            "type": "superchat",
            "text": data.get("message") or "",
            "user": (data.get("user_info") or {}).get("uname") or "",
            "price": data.get("price") or 0,
            "time": now_ms,
        }
    if cmd == "SEND_GIFT":
        data = obj.get("data") or {}
        return {
            "type": "gift",
            "text": f"{data.get('uname', '')} 送出 {data.get('giftName', '')} ×{data.get('num', 1)}",
            "user": data.get("uname") or "",
            "price": data.get("price") or 0,
            "time": now_ms,
        }
    if cmd in ("INTERACT_WORD", "INTERACT_WORD_V2"):
        data = obj.get("data") or {}
        uid = data.get("uid") or data.get("trigger_uid") or data.get("spmid_uid") or 0
        uname = str(data.get("uname") or "")
        if not uname and data.get("uinfo"):
            uname = (data["uinfo"].get("base") or {}).get("name") or ""
        if not uname and data.get("pb"):
            pb_uid, pb_name = pb_user(str(data["pb"]))
            uid = uid or pb_uid
            uname = pb_name
        if not uname:
            uname = f"用户 {uid}" if uid else "神秘观众"
        return {
            "type": "enter",
            "text": f"{uname} 进入直播间",
            "user": uname,
            "uid": int(uid or 0),
            "time": now_ms,
        }
    if cmd == "WATCHED_CHANGE":
        data = obj.get("data") or {}
        text = str(data.get("text_large") or data.get("text_small") or "")
        return {"type": "online", "text": text, "time": now_ms}
    if cmd in ("ONLINE_RANK_COUNT", "ONLINE_RANK_V2"):
        return None
    return None


@router.websocket("/ws/live/{room_id}")
async def live_danmaku(ws: WebSocket, room_id: int):
    settings = ws.app.state.settings
    auth = getattr(ws.app.state, "auth", AuthManager())
    if auth.disabled(settings):
        await ws.accept()
    else:
        try:
            validate_origin(ws, settings)
            session = auth.session(ws, settings)
            if session is None:
                raise AuthError(401, "auth_required", "需要应用登录")
            await ws.accept()
        except AuthError:
            await ws.close(code=status.WS_1008_POLICY_VIOLATION)
            return
    client = ws.app.state.bili
    try:
        info = await live_service.get_danmu_info(client, room_id)
    except Exception as exc:
        await ws.send_json({"type": "error", "message": f"无法连接直播弹幕: {exc}"})
        await ws.close()
        return
    uri = f"wss://{info['host']}:{info['wssPort']}/sub"
    headers = {
        "User-Agent": client.settings.user_agent,
        "Origin": "https://live.bilibili.com",
    }
    try:
        upstream = await _connect(uri, headers)
    except Exception as exc:
        await ws.send_json({"type": "error", "message": f"弹幕服务器连接失败: {exc}"})
        await ws.close()
        return
    auth = {
        "uid": 0,
        "roomid": int(room_id),
        "protover": 2,
        "platform": "web",
        "type": 2,
        "key": info["token"],
        "buvid": client.device_cookies.get("buvid3", ""),
    }
    await upstream.send(pack_packet(OP_AUTH, json.dumps(auth).encode("utf-8")))

    async def heartbeat() -> None:
        while True:
            await asyncio.sleep(25)
            await upstream.send(pack_packet(OP_HEARTBEAT, b"[object Object]"))

    heart = asyncio.create_task(heartbeat())

    recent: dict[tuple[str, str, str], float] = {}
    dedupe_types = {"enter", "gift", "superchat"}
    try:
        async for raw in upstream:
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
            for op, body in iter_packets(raw):
                if op == OP_MESSAGE and body:
                    for line in body.split(b"\x00"):
                        if not line.strip():
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError, UnicodeDecodeError, ValueError:
                            continue
                        if not isinstance(obj, dict):
                            continue
                        message = simplify_message(obj)
                        if not message:
                            continue
                        if message.get("type") in dedupe_types:
                            key = (
                                str(message.get("type")),
                                str(message.get("user") or ""),
                                str(message.get("text") or "")[:40],
                            )
                            now = time.time()
                            if now - recent.get(key, 0.0) < 2.0:
                                continue
                            recent[key] = now
                            if len(recent) > 400:
                                for stale in [k for k, ts in recent.items() if now - ts > 10]:
                                    recent.pop(stale, None)
                        await ws.send_json(message)
                elif op == OP_AUTH_REPLY:
                    await ws.send_json({"type": "connected", "message": "弹幕已连接"})
                elif op == OP_HEARTBEAT_REPLY:
                    pass
    except WebSocketDisconnect, RuntimeError:
        pass
    except Exception as exc:
        with contextlib.suppress(Exception):
            await ws.send_json({"type": "error", "message": str(exc)})
    finally:
        heart.cancel()
        with contextlib.suppress(Exception):
            await upstream.close()
        with contextlib.suppress(Exception):
            await ws.close()


def _ssl_context() -> Any:

    import ssl

    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


async def _connect(uri: str, headers: dict[str, str]):
    import inspect

    params = inspect.signature(websockets.connect).parameters
    kwargs: dict[str, Any] = {"ping_interval": None, "ping_timeout": None, "max_size": 2**22}
    if "additional_headers" in params:
        kwargs["additional_headers"] = headers
    elif "extra_headers" in params:
        kwargs["extra_headers"] = headers
    if uri.startswith("wss://"):
        kwargs["ssl"] = _ssl_context()
    return await websockets.connect(uri, **kwargs)
