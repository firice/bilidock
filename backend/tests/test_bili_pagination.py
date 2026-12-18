from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.bili import playlist as playlist_service
from app.bili import search as search_service
from app.bili import user as user_service


class FakeClient:
    def __init__(self, responses: list[dict[str, Any]], *, mid: str = "42") -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.logged_in = True
        self.user_cookies = {"DedeUserID": mid}
        self.settings = SimpleNamespace(secret_key="unit-test-secret", user_agent="test-agent")

    async def get_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append({"url": url, **kwargs})
        if not self.responses:
            raise AssertionError(f"unexpected request: {url}")
        return self.responses.pop(0)


def app_item(index: int) -> dict[str, Any]:
    return {
        "goto": "av",
        "param": str(1000 + index),
        "bvid": f"BV{index:08d}",
        "title": f"video-{index}",
        "cover": "https://example.test/cover.jpg",
    }


def archive(index: int) -> dict[str, Any]:
    return {
        "aid": 2000 + index,
        "bvid": f"BV{index:08d}",
        "title": f"archive-{index}",
        "pic": "https://example.test/cover.jpg",
    }


@pytest.mark.asyncio
async def test_app_cursor_uses_upstream_has_next_for_short_pages() -> None:
    client = FakeClient([{"data": {"item": [app_item(1)], "has_next": True}}])

    result = await user_service._videos_app(client, 42, "pubdate")

    assert result["hasMore"] is True
    assert result["lastAid"] == 1001


@pytest.mark.asyncio
async def test_app_cursor_respects_has_next_false_on_full_page() -> None:
    client = FakeClient([{"data": {"item": [app_item(index) for index in range(20)], "has_next": False}}])

    result = await user_service._videos_app(client, 42, "pubdate")

    assert result["hasMore"] is False


@pytest.mark.asyncio
async def test_series_uses_page_total_instead_of_count() -> None:
    client = FakeClient(
        [
            {
                "data": {
                    "archives": [archive(1)],
                    "meta": {"mid": 42, "name": "owner", "cover": ""},
                    "page": {"num": 1, "size": 30, "total": 31},
                }
            }
        ]
    )

    result = await playlist_service.get_series(client, 42, 7)

    assert result["count"] == 31
    assert result["hasMore"] is True


@pytest.mark.asyncio
async def test_user_collections_fetches_all_directory_pages() -> None:
    client = FakeClient(
        [
            {
                "data": {
                    "items_lists": {
                        "page": {"page_num": 1, "page_size": 20, "total": 21},
                        "seasons_list": [{"meta": {"season_id": 1, "name": "season-1"}}],
                        "series_list": [],
                    }
                }
            },
            {
                "data": {
                    "items_lists": {
                        "page": {"page_num": 2, "page_size": 20, "total": 21},
                        "seasons_list": [],
                        "series_list": [{"meta": {"series_id": 2, "name": "series-2"}}],
                    }
                }
            },
        ]
    )

    result = await user_service.get_collections(client, 42)

    assert [item["id"] for item in result["items"]] == [1, 2]
    assert [call["params"]["page_num"] for call in client.calls] == [1, 2]


@pytest.mark.asyncio
async def test_collected_folders_fetch_all_pages() -> None:
    first_page = [{"id": index, "title": f"folder-{index}", "media_count": 0} for index in range(1, 21)]
    second_page = [{"id": 21, "title": "folder-21", "media_count": 0}]
    client = FakeClient(
        [
            {"data": {"list": []}},
            {"data": {"count": 21, "list": first_page}},
            {"data": {"count": 21, "list": second_page}},
        ]
    )

    result = await playlist_service.get_my_fav_folders(client)

    assert len(result) == 21
    assert [call["params"].get("pn") for call in client.calls[1:]] == [1, 2]


@pytest.mark.asyncio
async def test_search_uses_raw_page_size_after_filtering_results() -> None:
    results = [{"type": "unsupported", "id": index, "title": f"item-{index}"} for index in range(20)]
    client = FakeClient([{"data": {"result": results}}])

    result = await search_service.search(client, "keyword")

    assert result["items"] == []
    assert result["hasMore"] is True
