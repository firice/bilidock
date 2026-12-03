from __future__ import annotations

from app.bili.parsers import img
from app.media_token import ALLOWED_MEDIA_HOSTS, decode, is_allowed


def test_common_bilibili_image_hosts_are_proxied():
    for raw in (
        "https://i0.hdslb.com/bfs/archive/a.jpg",
        "https://archive.biliimg.com/bfs/archive/b.jpg",
        "https://archive.bilibiliimg.com/bfs/archive/c.jpg",
    ):
        proxied = img(raw)
        assert proxied.startswith("/img?u=")
        token = proxied.split("u=", 1)[1]
        assert is_allowed(decode(token)), f"{raw} 被白名单挡住了（/img 会返回 400 bad_host）"


def test_other_hosts_still_rejected():
    assert not is_allowed("https://evil.example.com/x.jpg")
    assert not is_allowed("ftp://i0.hdslb.com/a.jpg")

    assert is_allowed("https://sub.i0.hdslb.com/a.jpg")
    assert not is_allowed("https://hdslb.com.evil.com/a.jpg")


def test_allowlist_keeps_existing_media_hosts():
    for host in ("bilivideo.com", "akamaized.net", "hdslb.com", "bilibili.com"):
        assert host in ALLOWED_MEDIA_HOSTS
