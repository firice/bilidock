from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.bili import comments as comments_service
from app.bili.client import MOBILE_UA
from app.bili.errors import NotFoundError


class RecordingClient:
    def __init__(self, pages: dict[str, dict[str, Any]], *, logged_in: bool = False):
        self.pages = pages
        self.logged_in = logged_in
        self.calls: list[dict[str, Any]] = []
        self.settings = SimpleNamespace(secret_key="unit-test-secret")

    async def get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        **_kwargs: Any,
    ) -> dict[str, Any]:
        query = dict(params or {})
        self.calls.append({"url": url, "params": query, "headers": dict(extra_headers or {})})

        key = str(query["pn"]) if "pn" in query else str(query.get("next", 0))
        return self.pages[key]

    @property
    def last(self) -> dict[str, Any]:
        return self.calls[-1]


def make_comment(rpid: int) -> dict[str, Any]:
    return {
        "rpid": rpid,
        "rpid_str": str(rpid),
        "oid": 80433022,
        "root": 0,
        "parent": 0,
        "ctime": 1700000000,
        "like": 3,
        "rcount": 0,
        "member": {
            "mid": 1000 + rpid,
            "uname": f"用户{rpid}",
            "avatar": "https://i0.hdslb.com/bfs/face/a.jpg",
            "level_info": {"current_level": 6},
            "vip": {"vipStatus": 0},
        },
        "content": {"message": f"评论{rpid}"},
        "replies": [],
    }


def make_payload(
    *,
    next_cursor: int,
    is_end: bool = False,
    replies: list[dict[str, Any]] | None = None,
    top: list[dict[str, Any]] | None = None,
    total: int = 120,
) -> dict[str, Any]:
    return {
        "code": 0,
        "data": {
            "replies": [make_comment(rpid) for rpid in range(1, 21)] if replies is None else replies,
            "top_replies": top or [],
            "cursor": {"next": next_cursor, "is_end": is_end, "all_count": total},
        },
    }


def make_reply_payload(
    *,
    count: int,
    size: int,
    replies: list[dict[str, Any]] | None = None,
    num: int = 1,
) -> dict[str, Any]:
    return {
        "code": 0,
        "data": {
            "replies": [make_comment(1)] if replies is None else replies,
            "page": {"num": num, "size": size, "count": count},
        },
    }


def make_empty_reply_page(*, count: int, size: int, num: int) -> dict[str, Any]:

    return {"code": 0, "data": {"replies": [], "page": {"num": num, "size": size, "count": count}}}


def reply_ids(start: int, stop: int) -> list[dict[str, Any]]:
    return [make_comment(rpid) for rpid in range(start, stop)]


class TestAppStyleRequest:
    async def test_request_hits_app_endpoint_with_mobile_ua(self):
        client = RecordingClient({"0": make_payload(next_cursor=2)})
        await comments_service.get_comments(client, 80433022)

        call = client.last
        assert call["url"] == "https://api.bilibili.com/x/v2/reply/main"
        assert call["url"].endswith("/x/v2/reply/main")
        assert "wbi" not in call["url"]
        assert call["params"] == {
            "oid": 80433022,
            "type": 1,
            "mode": 3,
            "next": 0,
            "plat": 2,
            "mobi_app": "android",
            "platform": "android",
            "ps": 20,
        }
        ua = call["headers"]["User-Agent"]
        assert ua == MOBILE_UA
        assert "Android" in ua and "Mobile" in ua


class TestCursorPagination:
    async def test_second_page_reuses_first_page_cursor(self):
        client = RecordingClient(
            {
                "0": make_payload(next_cursor=2),
                "2": make_payload(next_cursor=0, is_end=True, replies=[make_comment(101)]),
            }
        )

        first = await comments_service.get_comments(client, 80433022)
        assert first["next"] == "2"
        assert first["isEnd"] is False

        second = await comments_service.get_comments(client, 80433022, offset=first["next"])
        assert client.last["params"]["next"] == 2
        assert second["isEnd"] is True
        assert second["next"] == ""
        assert [item["id"] for item in second["items"]] == ["101"]

    async def test_new_mode_cursor_is_opaque_big_integer(self):
        client = RecordingClient(
            {
                "0": make_payload(next_cursor=206158),
                "206158": make_payload(next_cursor=206136, replies=[make_comment(201)]),
            }
        )

        first = await comments_service.get_comments(client, 80433022, sort="new")
        assert first["next"] == "206158"

        await comments_service.get_comments(client, 80433022, sort="new", offset=first["next"])
        assert client.last["params"]["next"] == 206158
        assert client.last["params"]["mode"] == 2

    async def test_zero_cursor_ends_even_without_is_end_flag(self):
        client = RecordingClient({"0": make_payload(next_cursor=0, is_end=False, replies=[make_comment(1)])})
        result = await comments_service.get_comments(client, 80433022)

        assert result["isEnd"] is True
        assert result["next"] == ""


class TestSortModes:
    @pytest.mark.parametrize(("sort", "mode"), [("hot", 3), ("new", 2), ("other", 3)])
    async def test_sort_maps_to_mode(self, sort: str, mode: int):
        client = RecordingClient({"0": make_payload(next_cursor=2)})
        await comments_service.get_comments(client, 80433022, sort=sort)

        assert client.last["params"]["mode"] == mode


class TestTopReplies:
    async def test_top_replies_only_on_first_page(self):
        top = make_comment(900)
        client = RecordingClient(
            {
                "0": make_payload(next_cursor=2, replies=[make_comment(1)], top=[top]),
                "2": make_payload(next_cursor=0, is_end=True, replies=[make_comment(2)], top=[top]),
            }
        )

        first = await comments_service.get_comments(client, 80433022)
        assert [item["id"] for item in first["items"]] == ["900", "1"]
        assert first["items"][0]["isTop"] is True
        assert first["items"][1]["isTop"] is False

        second = await comments_service.get_comments(client, 80433022, offset="2")
        assert [item["id"] for item in second["items"]] == ["2"]
        assert second["items"][0]["isTop"] is False


class TestResultShape:
    async def test_anonymous_full_page_is_not_limited(self):
        client = RecordingClient({"0": make_payload(next_cursor=2, total=1200)})
        result = await comments_service.get_comments(client, 80433022)

        assert result["total"] == 1200
        assert result["isEnd"] is False
        assert result["limited"] is False
        assert len(result["items"]) == 20
        assert set(result) == {
            "items",
            "next",
            "isEnd",
            "hasMore",
            "pageSize",
            "mode",
            "total",
            "totalReplies",
            "limited",
        }

    async def test_late_page_is_never_limited(self):
        client = RecordingClient(
            {"20": make_payload(next_cursor=0, is_end=True, replies=[make_comment(1)], total=1200)}
        )
        result = await comments_service.get_comments(client, 80433022, offset="20")

        assert result["isEnd"] is True
        assert result["limited"] is False

    async def test_anonymous_three_comment_cap_is_still_flagged(self):
        client = RecordingClient(
            {
                "0": make_payload(
                    next_cursor=0, is_end=True, replies=[make_comment(rpid) for rpid in (1, 2, 3)], total=999
                )
            }
        )
        result = await comments_service.get_comments(client, 80433022)

        assert result["isEnd"] is True
        assert result["limited"] is True
        assert len(result["items"]) == 3

    async def test_nested_replies_are_included_before_flagging_comment_cap(self):
        replies = [make_comment(rpid) for rpid in (1, 2)]
        replies[0]["rcount"] = 4
        replies[1]["rcount"] = 6
        client = RecordingClient({"0": make_payload(next_cursor=0, is_end=True, replies=replies, total=12)})

        result = await comments_service.get_comments(client, 80433022)

        assert result["limited"] is False

    async def test_total_reply_count_is_subtracted_before_comparing_visible_comments(self):
        top = make_comment(900)
        replies = [make_comment(1)]
        payload = make_payload(next_cursor=0, is_end=True, replies=replies, top=[top], total=12)
        payload["data"]["cursor"]["reply_count"] = 10
        client = RecordingClient({"0": payload})

        result = await comments_service.get_comments(client, 80433022)

        assert result["limited"] is False
        assert result["totalReplies"] == 10

    async def test_limited_top_level_comment_count_is_still_flagged_without_low_count_gate(self):
        replies = [make_comment(rpid) for rpid in range(1, 6)]
        client = RecordingClient({"0": make_payload(next_cursor=0, is_end=True, replies=replies, total=100)})

        result = await comments_service.get_comments(client, 80433022)

        assert result["limited"] is True

    async def test_logged_in_is_never_limited(self):
        client = RecordingClient(
            {"0": make_payload(next_cursor=0, is_end=True, replies=[make_comment(1)], total=999)}, logged_in=True
        )
        assert (await comments_service.get_comments(client, 80433022))["limited"] is False

    async def test_empty_data_raises_not_found(self):
        client = RecordingClient({"0": {"code": -404, "data": None}})
        with pytest.raises(NotFoundError):
            await comments_service.get_comments(client, 80433022)


class TestReplies:
    async def test_replies_use_app_style_params_with_mobile_ua(self):
        payload = make_reply_payload(count=25, size=20)
        client = RecordingClient({"1": payload})

        result = await comments_service.get_replies(client, 80433022, root=123)

        assert client.last["url"] == "https://api.bilibili.com/x/v2/reply/reply"
        assert client.last["params"] == {
            "type": 1,
            "oid": 80433022,
            "root": 123,
            "pn": 1,
            "ps": 20,
            "web_location": 333.788,
            "plat": 2,
            "mobi_app": "android",
            "platform": "android",
        }
        assert client.last["headers"]["User-Agent"] == MOBILE_UA
        assert result["total"] == 25
        assert result["totalPages"] == 2
        assert result["pageSize"] == 20
        assert result["isEnd"] is False
        assert result["hasMore"] is True
        assert result["nextPage"] == 2

    async def test_second_page_is_fetched_with_pn_not_next(self):
        client = RecordingClient(
            {
                "1": make_reply_payload(count=37, size=20, replies=reply_ids(1, 21)),
                "2": make_reply_payload(count=37, size=20, num=2, replies=reply_ids(21, 38)),
            }
        )

        first = await comments_service.get_replies(client, 80433022, root=123)
        assert len(first["items"]) == 20
        assert first["nextPage"] == 2

        second = await comments_service.get_replies(client, 80433022, root=123, page=first["nextPage"])
        assert client.last["params"]["pn"] == 2
        assert client.last["params"]["plat"] == 2
        assert [item["id"] for item in second["items"]] == [str(rpid) for rpid in range(21, 38)]
        assert second["isEnd"] is True
        assert second["nextPage"] == 0

    async def test_pages_batch_merges_multiple_upstream_pages_and_dedupes(self):
        client = RecordingClient(
            {
                "1": make_reply_payload(count=37, size=20, replies=reply_ids(1, 21)),
                "2": make_reply_payload(count=37, size=20, num=2, replies=[make_comment(20), *reply_ids(21, 38)]),
            }
        )

        result = await comments_service.get_replies(client, 80433022, root=123, pages=2)

        ids = [item["id"] for item in result["items"]]
        assert len(ids) == 37
        assert len(set(ids)) == 37
        assert result["pagesFetched"] == 2
        assert result["total"] == 37
        assert result["isEnd"] is True
        assert result["hasMore"] is False

    async def test_pages_batch_stops_once_total_is_reached(self):
        client = RecordingClient(
            {
                "1": make_reply_payload(count=25, size=20, replies=reply_ids(1, 21)),
                "2": make_reply_payload(count=25, size=20, num=2, replies=reply_ids(21, 26)),
            }
        )

        result = await comments_service.get_replies(client, 80433022, root=123, pages=3)

        assert len(client.calls) == 2
        assert result["pagesFetched"] == 2
        assert len(result["items"]) == 25
        assert result["isEnd"] is True

    async def test_pages_batch_stops_on_empty_page(self):
        client = RecordingClient(
            {
                "1": make_reply_payload(count=60, size=20, replies=reply_ids(1, 21)),
                "2": make_empty_reply_page(count=60, size=20, num=2),
            }
        )

        result = await comments_service.get_replies(client, 80433022, root=123, pages=3)

        assert len(client.calls) == 2
        assert result["pagesFetched"] == 2
        assert result["isEnd"] is True

    async def test_empty_out_of_range_page_ends_and_keeps_total(self):
        client = RecordingClient({"2": make_empty_reply_page(count=25, size=20, num=2)})

        result = await comments_service.get_replies(client, 80433022, root=123, page=2)

        assert result["items"] == []
        assert result["isEnd"] is True
        assert result["hasMore"] is False
        assert result["nextPage"] == 0
        assert result["total"] == 25
        assert result["totalPages"] == 2

    async def test_page_beyond_last_reports_end_with_upstream_total_pages(self):
        client = RecordingClient({"174": make_empty_reply_page(count=3458, size=20, num=174)})

        result = await comments_service.get_replies(client, 80433022, root=123, page=174)

        assert result["isEnd"] is True
        assert result["totalPages"] == 173
        assert result["total"] == 3458

    async def test_short_page_keeps_has_more(self):

        client = RecordingClient({"1": make_reply_payload(count=3458, size=20, replies=reply_ids(1, 20))})

        result = await comments_service.get_replies(client, 80433022, root=123)

        assert len(result["items"]) == 19
        assert result["hasMore"] is True
        assert result["nextPage"] == 2

    async def test_root_without_replies_ends_immediately(self):
        client = RecordingClient({"1": make_empty_reply_page(count=0, size=20, num=1)})

        result = await comments_service.get_replies(client, 80433022, root=123)

        assert result["items"] == []
        assert result["total"] == 0
        assert result["totalPages"] == 1
        assert result["isEnd"] is True


class TestCommentsRoute:
    async def test_route_forwards_sort_and_cursor(self, api, app):
        client = RecordingClient({"0": make_payload(next_cursor=2), "2": make_payload(next_cursor=0, is_end=True)})
        app.state.bili = client

        first = (await api.get("/api/video/BV1GJ411x7h7/comments", params={"aid": 80433022, "sort": "new"})).json()
        assert first["next"] == "2"
        assert first["isEnd"] is False
        assert client.last["params"]["mode"] == 2

        second = (await api.get("/api/video/BV1GJ411x7h7/comments", params={"aid": 80433022, "offset": "2"})).json()
        assert client.last["params"]["next"] == 2
        assert second["isEnd"] is True


class TestPageSize:
    @pytest.mark.parametrize(
        ("requested", "expected"),
        [(10, 10), (20, 20), (30, 30), (5, 10), (-3, 20), (0, 20), (99, 30)],
    )
    async def test_comment_ps_is_clamped_to_app_channel_range(self, requested: int, expected: int):
        client = RecordingClient({"0": make_payload(next_cursor=2)})

        result = await comments_service.get_comments(client, 80433022, ps=requested)

        assert client.last["params"]["ps"] == expected
        assert result["pageSize"] == expected

    async def test_comment_ps_defaults_to_20(self):
        client = RecordingClient({"0": make_payload(next_cursor=2)})

        result = await comments_service.get_comments(client, 80433022)

        assert client.last["params"]["ps"] == 20
        assert result["pageSize"] == 20

    @pytest.mark.parametrize(("requested", "expected"), [(10, 10), (20, 20), (5, 10), (30, 20), (99, 20)])
    async def test_reply_ps_is_clamped_to_upstream_cap_of_20(self, requested: int, expected: int):

        client = RecordingClient({"1": make_reply_payload(count=25, size=expected)})

        result = await comments_service.get_replies(client, 80433022, root=123, ps=requested)

        assert client.last["params"]["ps"] == expected
        assert result["pageSize"] == expected

    async def test_reply_ps_defaults_to_20(self):
        client = RecordingClient({"1": make_reply_payload(count=25, size=20)})

        result = await comments_service.get_replies(client, 80433022, root=123)

        assert client.last["params"]["ps"] == 20
        assert result["pageSize"] == 20

    @pytest.mark.parametrize(("requested", "expected"), [(0, 1), (-2, 1), (99, 5)])
    async def test_pages_batch_is_clamped_to_1_5(self, requested: int, expected: int):
        client = RecordingClient(
            {
                str(pn): make_reply_payload(count=500, size=20, num=pn, replies=reply_ids(pn * 100, pn * 100 + 20))
                for pn in range(1, 7)
            }
        )

        result = await comments_service.get_replies(client, 80433022, root=123, pages=requested)

        assert result["pagesFetched"] == expected
        assert len(client.calls) == expected


class TestResponseContract:
    async def test_comment_page_exposes_infinite_scroll_fields(self):
        client = RecordingClient({"0": make_payload(next_cursor=2, total=1226)})

        result = await comments_service.get_comments(client, 80433022)

        assert result["pageSize"] == 20
        assert result["mode"] == "hot"
        assert result["hasMore"] is True
        assert result["isEnd"] is False
        assert result["total"] == 1226
        assert result["totalReplies"] == 0
        assert len(result["items"]) == 20

    @pytest.mark.parametrize(
        ("sort", "mode_name", "mode_value"),
        [("hot", "hot", 3), ("new", "new", 2), ("other", "hot", 3)],
    )
    async def test_mode_field_mirrors_sort(self, sort: str, mode_name: str, mode_value: int):
        client = RecordingClient({"0": make_payload(next_cursor=2)})

        result = await comments_service.get_comments(client, 80433022, sort=sort)

        assert result["mode"] == mode_name
        assert client.last["params"]["mode"] == mode_value

    async def test_total_replies_uses_upstream_cursor_field_when_present(self):
        payload = make_payload(next_cursor=2)
        payload["data"]["cursor"]["reply_count"] = 7
        client = RecordingClient({"0": payload})

        result = await comments_service.get_comments(client, 80433022)

        assert result["totalReplies"] == 7

    async def test_is_end_clears_next_and_has_more(self):
        client = RecordingClient({"0": make_payload(next_cursor=0, is_end=True, replies=[make_comment(1)])})

        result = await comments_service.get_comments(client, 80433022)

        assert result["isEnd"] is True
        assert result["hasMore"] is False
        assert result["next"] == ""

    async def test_short_page_keeps_has_more_when_cursor_advances(self):

        short_page = [make_comment(rpid) for rpid in range(1, 19)]
        client = RecordingClient({"0": make_payload(next_cursor=206202, replies=short_page)})

        result = await comments_service.get_comments(client, 80433022, sort="new")

        assert len(result["items"]) == 18
        assert result["hasMore"] is True
        assert result["next"] == "206202"


class TestReplyResponseContract:
    async def test_reply_page_exposes_page_size_and_has_more(self):
        client = RecordingClient({"1": make_reply_payload(count=25, size=20)})

        result = await comments_service.get_replies(client, 80433022, root=123)

        assert set(result) == {
            "items",
            "page",
            "pageSize",
            "pagesFetched",
            "nextPage",
            "totalPages",
            "isEnd",
            "hasMore",
            "total",
        }
        assert result["page"] == 1
        assert result["pageSize"] == 20
        assert result["totalPages"] == 2
        assert result["isEnd"] is False
        assert result["hasMore"] is True
        assert result["nextPage"] == 2

    async def test_reply_last_page_has_no_more(self):
        client = RecordingClient({"2": make_reply_payload(count=25, size=20, num=2, replies=reply_ids(21, 26))})

        result = await comments_service.get_replies(client, 80433022, root=123, page=2)

        assert result["isEnd"] is True
        assert result["hasMore"] is False
        assert result["nextPage"] == 0
        assert result["totalPages"] == 2


class TestRoutePageSize:
    async def test_comments_route_forwards_ps(self, api, app):
        client = RecordingClient({"0": make_payload(next_cursor=2)})
        app.state.bili = client

        response = await api.get("/api/video/BV1GJ411x7h7/comments", params={"aid": 80433022, "ps": 30})
        body = response.json()

        assert response.status_code == 200
        assert client.last["params"]["ps"] == 30
        assert body["pageSize"] == 30
        assert body["mode"] == "hot"

    @pytest.mark.parametrize("ps", [9, 31, 50])
    async def test_comments_route_rejects_out_of_range_ps(self, api, app, ps: int):
        client = RecordingClient({"0": make_payload(next_cursor=2)})
        app.state.bili = client

        response = await api.get("/api/video/BV1GJ411x7h7/comments", params={"aid": 80433022, "ps": ps})

        assert response.status_code == 422

    async def test_replies_route_forwards_ps(self, api, app):
        client = RecordingClient({"1": make_reply_payload(count=25, size=20)})
        app.state.bili = client

        response = await api.get("/api/comments/80433022/replies", params={"root": 123, "ps": 20})
        body = response.json()

        assert response.status_code == 200
        assert client.last["params"]["ps"] == 20
        assert body["pageSize"] == 20
        assert body["nextPage"] == 2
        assert body["hasMore"] is True

    async def test_replies_route_defaults_to_ps_20_and_single_page(self, api, app):
        client = RecordingClient({"1": make_reply_payload(count=37, size=20)})
        app.state.bili = client

        body = (await api.get("/api/comments/80433022/replies", params={"root": 123})).json()

        assert client.last["params"]["ps"] == 20
        assert client.last["params"]["pn"] == 1
        assert client.last["params"]["plat"] == 2
        assert body["pagesFetched"] == 1
        assert body["total"] == 37
        assert body["hasMore"] is True

    async def test_replies_route_forwards_pages_batch(self, api, app):
        client = RecordingClient(
            {
                "1": make_reply_payload(count=37, size=20, replies=reply_ids(1, 21)),
                "2": make_reply_payload(count=37, size=20, num=2, replies=reply_ids(21, 38)),
            }
        )
        app.state.bili = client

        body = (await api.get("/api/comments/80433022/replies", params={"root": 123, "pages": 2})).json()

        assert body["pagesFetched"] == 2
        assert len(body["items"]) == 37
        assert body["isEnd"] is True

    async def test_replies_route_rejects_out_of_range_ps(self, api, app):
        client = RecordingClient({"1": make_reply_payload(count=25, size=10)})
        app.state.bili = client

        response = await api.get("/api/comments/80433022/replies", params={"root": 123, "ps": 5})

        assert response.status_code == 422

    @pytest.mark.parametrize("pages", [0, 6])
    async def test_replies_route_rejects_out_of_range_pages(self, api, app, pages: int):
        client = RecordingClient({"1": make_reply_payload(count=25, size=20)})
        app.state.bili = client

        response = await api.get("/api/comments/80433022/replies", params={"root": 123, "pages": pages})

        assert response.status_code == 422
