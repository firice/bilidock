from __future__ import annotations

import pytest

from app.bili.client import av2bv, bv2av, human_duration, parse_int, wbi_sign
from app.bili.parsers import (
    duration_of,
    img,
    live_item,
    owner_of,
    stat_of,
    strip_html,
    user_item,
    video_item_from_archive,
    video_item_from_view,
)
from app.linkhandler import parse_url
from app.media_token import (
    ALLOWED_MEDIA_HOSTS,
    decode,
    image_proxied,
    is_allowed,
    normalise_image_url,
    proxied,
    sign,
    verify,
)

SECRET = "unit-test-secret"


class TestParsers:
    def test_strip_html_unescapes_entities(self):
        assert strip_html("<em>标题</em> &amp; 副标题") == "标题 & 副标题"

    def test_duration_accepts_multiple_shapes(self):
        assert duration_of(213) == 213
        assert duration_of("213") == 213
        assert duration_of("03:33") == 213
        assert duration_of("1:02:03") == 3723
        assert duration_of(None) == 0
        assert duration_of("garbage") == 0

    def test_stat_of_normalises_aliases(self):
        stat = stat_of({"play": 10, "video_review": 5, "favorites": 3, "comment": 2})
        assert stat["view"] == 10
        assert stat["danmaku"] == 5
        assert stat["favorite"] == 3
        assert stat["reply"] == 2

    def test_img_goes_through_same_origin_proxy(self):
        proxied_url = img("//i0.hdslb.com/bfs/archive/abc.jpg", SECRET)
        assert proxied_url.startswith("/img?u=")
        assert "sig=" in proxied_url
        assert "https://i0.hdslb.com" not in proxied_url
        assert img(None) == ""

    def test_owner_of_falls_back_to_avatar_field(self):
        owner = owner_of({"uid": 7, "uname": "UP", "avatar": "https://i0.hdslb.com/a.jpg"}, secret=SECRET)
        assert owner == {"mid": 7, "name": "UP", "avatar": owner["avatar"]}
        assert owner["avatar"].startswith("/img?u=")

    def test_video_item_from_view_picks_selected_page(self):
        payload = {
            "bvid": "BV1xx411c7mD",
            "aid": 1,
            "title": "<em>标题</em>",
            "pic": "//i0.hdslb.com/cover.jpg",
            "duration": 600,
            "owner": {"mid": 9, "name": "UP", "face": "//i0.hdslb.com/face.jpg"},
            "stat": {"view": 100, "danmaku": 20, "like": 5, "reply": 3, "favorite": 2, "coin": 1, "share": 4},
            "pages": [
                {"cid": 111, "page": 1, "part": "P1", "duration": 300},
                {"cid": 222, "page": 2, "part": "P2", "duration": 300},
            ],
            "pubdate": 1700000000,
            "is_paid": 1,
        }
        item = video_item_from_view(payload, page=2, secret=SECRET)
        assert item["bvid"] == "BV1xx411c7mD"
        assert item["cid"] == 222
        assert item["title"] == "标题"
        assert item["duration"] == 600
        assert item["page"] == 2
        assert item["stat"]["view"] == 100
        assert "付费" in item["badges"]
        assert item["cover"].startswith("/img?u=")

    def test_video_item_from_archive_supports_rcmd_shape(self):
        item = video_item_from_archive(
            {
                "id": 170001,
                "bvid": "BV1xx411c7mD",
                "title": "推荐视频",
                "pic": "//i0.hdslb.com/a.jpg",
                "duration": "12:34",
                "play": 1234,
                "author": "UP",
                "mid": 7,
                "upic": "//i0.hdslb.com/f.jpg",
            },
            secret=SECRET,
        )
        assert item["duration"] == 754
        assert item["stat"]["view"] == 1234
        assert item["owner"]["name"] == "UP"
        assert item["owner"]["avatar"].startswith("/img?u=")

    def test_video_item_from_archive_uses_numeric_id_without_goto(self):
        item = video_item_from_archive({"id": 80433022, "title": "视频"}, secret=SECRET)
        assert item["aid"] == 80433022
        assert item["bvid"] == "BV1GJ411x7h7"

    def test_live_item_normalises_room_fields(self):
        item = live_item(
            {
                "roomid": 6,
                "title": "直播标题",
                "cover": "//i0.hdslb.com/room.jpg",
                "uname": "主播",
                "uid": 5,
                "online": 1234,
                "area_v2_name": "游戏",
                "live_status": 1,
            },
            secret=SECRET,
        )
        assert item["type"] == "live"
        assert item["roomId"] == 6
        assert item["owner"]["name"] == "主播"
        assert item["stat"]["online"] == 1234
        assert item["badges"] == ["直播中"]
        assert item["area"] == "游戏"

    def test_live_item_marks_offline_rooms(self):
        assert live_item({"roomid": 1, "live_status": 0}, secret=SECRET)["badges"] == ["未开播"]

    def test_user_item_keeps_search_fields(self):
        item = user_item(
            {
                "mid": 42,
                "uname": "名字",
                "upic": "//i0.hdslb.com/f.jpg",
                "usign": "签名",
                "fans": 10,
                "videos": 3,
                "level": 6,
            },
            secret=SECRET,
        )
        assert item["type"] == "user"
        assert item["mid"] == 42
        assert item["name"] == "名字"
        assert item["sign"] == "签名"
        assert item["fans"] == 10
        assert item["badges"] == ["UP 主"]


class TestClientHelpers:
    def test_parse_int_handles_strings_and_junk(self):
        assert parse_int("42") == 42
        assert parse_int(42.9) == 42
        assert parse_int(None) == 0
        assert parse_int("abc", -1) == -1

    def test_human_duration_and_formatting(self):
        assert human_duration(0) == "00:00"
        assert human_duration(65) == "01:05"
        assert human_duration(3725) == "1:02:05"
        assert parse_int("42") == 42
        assert parse_int(42.9) == 42
        assert parse_int(None) == 0
        assert parse_int("abc", -1) == -1

    def test_av_bv_conversion_roundtrip(self):
        bvid = av2bv(80433022)
        assert bvid == "BV1GJ411x7h7"
        assert bv2av(bvid) == 80433022
        with pytest.raises(ValueError):
            bv2av("BVnot-a-bvid")

    def test_wbi_sign_stringifies_and_adds_wts(self):
        signed = wbi_sign({"b": 2, "a": 1, "empty": None}, "mixin")
        assert signed["a"] == "1"
        assert signed["b"] == "2"
        assert "empty" not in signed
        assert signed["wts"].isdigit()
        assert len(signed["w_rid"]) == 32

    def test_wbi_sign_is_order_independent(self):
        first = wbi_sign({"a": 1, "b": 2}, "mixin")
        second = wbi_sign({"b": 2, "a": 1}, "mixin")
        assert first["w_rid"] == second["w_rid"]

    def test_wbi_sign_depends_on_mixin_key(self):
        assert wbi_sign({"a": 1}, "x")["w_rid"] != wbi_sign({"a": 1}, "y")["w_rid"]


class TestMediaToken:
    def test_sign_and_verify(self):
        signature = sign("secret", "https://example.com/a.mp4")
        assert len(signature) == 32
        assert verify("secret", "https://example.com/a.mp4", signature)
        assert not verify("secret", "https://example.com/b.mp4", signature)
        assert not verify("other", "https://example.com/a.mp4", signature)
        assert not verify("secret", "", signature)

    def test_proxied_roundtrip(self):
        url = "https://cn-xxx.bilivideo.com/video.m4s?e=123"
        path = proxied(url, "secret")
        assert path.startswith("/media?u=")
        token = path.split("u=")[1].split("&")[0]
        assert decode(token) == url
        assert verify("secret", url, path.split("sig=")[1])

    def test_image_proxy_has_signature(self):
        path = image_proxied("https://i0.hdslb.com/a.jpg", SECRET)
        assert path.startswith("/img?u=")
        assert "sig=" in path
        assert decode(path.split("u=")[1].split("&")[0]) == "https://i0.hdslb.com/a.jpg"
        assert verify(SECRET, "https://i0.hdslb.com/a.jpg", path.split("sig=", 1)[1])
        assert image_proxied("https://i0.hdslb.com/a.jpg") == ""

    def test_decode_rejects_invalid_base64(self):
        with pytest.raises(ValueError):
            decode("!!!not-base64!!!")

    def test_normalise_image_url_upgrades_raw_and_legacy_urls(self):
        raw = "https://i0.hdslb.com/bfs/archive/a.jpg"
        signed = image_proxied(raw, SECRET)
        legacy = signed.split("&sig=", 1)[0]

        assert normalise_image_url(raw, SECRET) == signed
        assert normalise_image_url(legacy, SECRET) == signed
        assert normalise_image_url("http://127.0.0.1/a.jpg", SECRET) == ""

    @pytest.mark.parametrize(
        "url,allowed",
        [
            ("https://cn-xxx.bilivideo.com/a.m4s", True),
            ("https://upos-sz-mirrorcos.bilivideo.com/a.m4s", True),
            ("https://upos-lcdn-cqgl01.solseed.cn/a.m4s", True),
            ("https://i0.hdslb.com/a.jpg", True),
            ("https://api.bilibili.com/x", True),
            ("https://evil.com/a.mp4", True),
            ("https://edge-17.cdn.example/a.m4a", True),
            ("http://127.0.0.1/a.mp4", False),
            ("file:///etc/passwd", False),
            ("https://bilivideo.com.evil.com/a", True),
            ("", False),
        ],
    )
    def test_host_allowlist(self, url, allowed):
        assert is_allowed(url) is allowed

    def test_public_cdn_hosts_are_not_fixed_to_a_allowlist(self):
        assert ALLOWED_MEDIA_HOSTS is None
        for raw in (
            "https://i0.hdslb.com/bfs/archive/a.jpg",
            "https://archive.biliimg.com/bfs/archive/b.jpg",
            "https://archive.bilibiliimg.com/bfs/archive/c.jpg",
        ):
            path = image_proxied(raw, SECRET)
            assert path.startswith("/img?u=")
            assert is_allowed(decode(path.split("u=", 1)[1].split("&", 1)[0]))
        assert is_allowed("https://sub.i0.hdslb.com/a.jpg")
        assert is_allowed("https://hdslb.com.evil.com/a.jpg")
        assert not is_allowed("ftp://i0.hdslb.com/a.jpg")


class TestLinkHandler:
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.bilibili.com/video/BV1GJ411x7h7",
            "https://www.bilibili.com/video/BV1GJ411x7h7/?p=3&spm_id_from=333.999",
            "BV1GJ411x7h7",
        ],
    )
    def test_video_links(self, url):
        parsed = parse_url(url)
        assert parsed["type"] == "video"
        assert parsed["bvid"] == "BV1GJ411x7h7"

    def test_video_page_param(self):
        assert parse_url("https://www.bilibili.com/video/BV1GJ411x7h7?p=4")["page"] == 4

    def test_av_link_is_converted(self):
        parsed = parse_url("https://www.bilibili.com/video/av80433022")
        assert parsed["bvid"] == "BV1GJ411x7h7"

    def test_bangumi_links(self):
        assert parse_url("https://www.bilibili.com/bangumi/play/ss28747")["seasonId"] == 28747
        assert parse_url("https://www.bilibili.com/bangumi/play/ep733316")["epId"] == 733316

    def test_space_and_collection_links(self):
        user = parse_url("https://space.bilibili.com/946974")
        assert user == {"type": "user", "mid": 946974, "url": "https://space.bilibili.com/946974"}

        season = parse_url("https://space.bilibili.com/946974/channel/collectiondetail?sid=123")
        assert season["type"] == "playlist" and season["kind"] == "season" and season["id"] == 123

        series = parse_url("https://space.bilibili.com/946974/channel/seriesdetail?sid=456")
        assert series["kind"] == "series" and series["id"] == 456

    def test_live_links(self):
        assert parse_url("https://live.bilibili.com/6")["roomId"] == 6
        assert parse_url("https://live.bilibili.com/h5/22603245")["roomId"] == 22603245

    def test_medialist_link(self):
        parsed = parse_url(
            "https://www.bilibili.com/medialist/play/ml123?business=space_collection&business_id=99&mid=7"
        )
        assert parsed["type"] == "playlist"
        assert parsed["kind"] == "season"
        assert parsed["id"] == 99
        assert parsed["mid"] == 7

    def test_short_links(self):
        assert parse_url("https://b23.tv/abc123")["type"] == "shortlink"

    def test_unknown_links(self):
        assert parse_url("https://example.com/watch?v=1") is None
        assert parse_url("") is None
