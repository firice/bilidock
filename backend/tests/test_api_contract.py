from __future__ import annotations

from app.bili import search as search_service
from app.main import create_app


def test_openapi_exposes_agent_and_download_routes():
    spec = create_app().openapi()
    paths = spec["paths"]
    assert "/api/video/{bvid}/formats" in paths
    assert "/api/video/{bvid}/stream" in paths
    assert "/api/video/{bvid}/audio" in paths
    assert "/api/video/{bvid}/danmaku/export" in paths
    assert "/api/download/batch" in paths
    assert "/api/agent/manifest" in paths
    assert "/api/agent/tools" in paths


def test_search_aliases_are_registered():
    assert search_service.SEARCH_TYPES["channel"] == "bili_user"
    assert search_service.SEARCH_TYPES["album"] == "media_bangumi"
    assert search_service.SEARCH_TYPES["article"] == "article"
    assert search_service.SEARCH_TYPES["topic"] == "topic"


def test_formats_cid_is_optional():
    spec = create_app().openapi()
    params = spec["paths"]["/api/video/{bvid}/formats"]["get"]["parameters"]
    cid = next(item for item in params if item["name"] == "cid")
    assert cid["required"] is False
