from __future__ import annotations

import hashlib

from app.bili.client import av2bv, bv2av, human_duration, parse_int, wbi_sign
from app.linkhandler import parse_url
from app.media_token import decode, image_proxied, is_allowed, proxied, verify


def test_bv_av_roundtrip():
    assert av2bv(170001) == "BV17x411w7KC"
    assert bv2av("BV17x411w7KC") == 170001
    for aid in (1, 80433022, 117708561647224):
        assert bv2av(av2bv(aid)) == aid


def test_wbi_sign():
    params = {"b": 2, "a": 1, "special": "!()*'"}
    signed = wbi_sign(params, "mixin")
    query = "a=1&b=2&special=" + "%21%28%29%2A%27" + "&wts=" + signed["wts"]
    expected = hashlib.md5((query + "mixin").encode()).hexdigest()
    assert signed["w_rid"] == expected
    assert signed["wts"].isdigit()


def test_media_token():
    url = "https://cn-hbxy-cu-01.bilivideo.com/video.m4s?e=1&dead=2"
    token = proxied(url, "secret")
    assert token.startswith("/media?u=")
    decoded = decode(token.split("u=")[1].split("&")[0])
    assert decoded == url
    sig = token.split("sig=")[1]
    assert verify("secret", url, sig)
    assert not verify("other", url, sig)
    assert not verify("secret", url + "x", sig)


def test_media_allowlist():
    assert is_allowed("https://upos-sz-mirrorcos.bilivideo.com/a.m4s")
    assert is_allowed("https://i0.hdslb.com/bfs/archive/a.jpg")
    assert is_allowed("https://api.live.bilibili.com/x.m3u8")
    assert not is_allowed("https://evilbilivideo.com/a.m4s")
    assert not is_allowed("file:///etc/passwd")
    assert not is_allowed("http://127.0.0.1:8080/api/health")


def test_image_proxied():
    path = image_proxied("https://i0.hdslb.com/bfs/archive/a.jpg")
    assert path.startswith("/img?u=")
    assert decode(path.split("u=")[1]) == "https://i0.hdslb.com/bfs/archive/a.jpg"


def test_formatting():
    assert human_duration(65) == "01:05"
    assert human_duration(3700) == "1:01:40"
    assert human_duration(0) == "00:00"
    assert parse_int("123") == 123
    assert parse_int(None) == 0
    assert parse_int("bad", 7) == 7


def test_linkhandler():
    assert parse_url("https://www.bilibili.com/video/BV17x411w7KC/?p=2")["page"] == 2
    assert parse_url("https://www.bilibili.com/video/av170001")["bvid"] == "BV17x411w7KC"
    user = parse_url("https://space.bilibili.com/2")
    assert user["type"] == "user" and user["mid"] == 2
    assert parse_url("https://live.bilibili.com/6")["roomId"] == 6
    assert parse_url("https://www.bilibili.com/bangumi/play/ss28747")["seasonId"] == 28747
    medialist = parse_url(
        "https://www.bilibili.com/medialist/play/12345?business=space_collection&business_id=12345&mid=2"
    )
    assert medialist["type"] == "playlist" and medialist["id"] == 12345 and medialist["mid"] == 2
    assert parse_url("https://example.com/video/BV17x411w7KC")["bvid"] == "BV17x411w7KC"
    assert parse_url("not a url") is None
