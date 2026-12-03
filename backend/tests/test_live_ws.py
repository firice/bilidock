from __future__ import annotations

import json
import struct
import zlib

from app.routers.live_ws import HEADER, OP_MESSAGE, iter_packets, pack_packet

DANMAKU = {"cmd": "DANMU_MSG", "info": [[0, 1, 25, 16711680], "你好", [1, "R0kka"]]}


def _pack(op: int, body: bytes, version: int = 1) -> bytes:
    return HEADER.pack(16 + len(body), 16, version, op, 1) + body


def test_plain_packet_is_yielded_as_is() -> None:
    packets = list(iter_packets(pack_packet(OP_MESSAGE, json.dumps(DANMAKU).encode())))
    assert len(packets) == 1
    op, body = packets[0]
    assert op == OP_MESSAGE
    assert json.loads(body)["cmd"] == "DANMU_MSG"


def test_zlib_frame_is_unpacked_recursively() -> None:

    inner = pack_packet(OP_MESSAGE, json.dumps(DANMAKU).encode())
    outer = _pack(OP_MESSAGE, zlib.compress(inner), version=2)
    packets = list(iter_packets(outer))
    assert len(packets) == 1
    assert json.loads(packets[0][1])["info"][1] == "你好"


def test_zlib_frame_with_many_inner_packets() -> None:
    inner = b"".join(
        pack_packet(OP_MESSAGE, json.dumps({**DANMAKU, "cmd": f"DANMU_MSG:{i}"}).encode()) for i in range(3)
    )
    outer = _pack(OP_MESSAGE, zlib.compress(inner), version=2)
    packets = list(iter_packets(outer))
    assert len(packets) == 3
    assert [json.loads(body)["cmd"] for _, body in packets] == [
        "DANMU_MSG:0",
        "DANMU_MSG:1",
        "DANMU_MSG:2",
    ]


def test_brotli_frame_is_unpacked() -> None:
    import brotli

    inner = pack_packet(OP_MESSAGE, json.dumps(DANMAKU).encode())
    outer = _pack(OP_MESSAGE, brotli.compress(inner), version=3)
    packets = list(iter_packets(outer))
    assert len(packets) == 1
    assert json.loads(packets[0][1])["cmd"] == "DANMU_MSG"


def test_broken_compressed_body_does_not_raise() -> None:
    outer = _pack(OP_MESSAGE, b"\x00\xfc\x00\x00", version=2)
    packets = list(iter_packets(outer))
    assert len(packets) == 1

    assert packets[0][1] == b"\x00\xfc\x00\x00"


def test_heartbeat_reply_packet() -> None:
    popularity = struct.pack(">I", 12345)
    packets = list(iter_packets(_pack(3, popularity)))
    assert packets == [(3, popularity)]
