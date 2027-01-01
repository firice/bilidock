from __future__ import annotations

from app.bili import search as search_service
from app.main import create_app


def test_openapi_exposes_agent_and_download_routes():
    spec = create_app().openapi()
    paths = spec["paths"]
    assert "/api/asr/upload" in paths
    assert "/api/asr/jobs" in paths
    assert "/api/asr/jobs/{job_id}" in paths
    assert "/api/asr/openai/models" in paths
    assert "/api/asr/translate/models" in paths
    assert "/api/video/{bvid}/formats" in paths
    assert "/api/video/{bvid}/stream" in paths
    assert "/api/video/{bvid}/audio" in paths
    assert "/api/video/{bvid}/danmaku/export" in paths
    assert "/api/download/batch" in paths
    assert "/api/agent/manifest" in paths
    assert "/api/agent/tools" in paths
    assert "/media/bili" in paths
    assert "未保存的地址和 Key 只用于本次请求" in paths["/api/asr/openai/models"]["post"]["description"]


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


def test_video_subtitles_and_comment_replies_declare_required_parameters():
    spec = create_app().openapi()
    subtitle_params = spec["paths"]["/api/video/{bvid}/subtitles"]["get"]["parameters"]
    assert {item["name"] for item in subtitle_params} >= {"cid", "aid"}
    replies_params = spec["paths"]["/api/comments/{aid}/replies"]["get"]["parameters"]
    assert {item["name"] for item in replies_params} >= {"root", "pn", "ps", "pages"}


def test_openapi_validation_errors_match_runtime_envelope():
    spec = create_app().openapi()
    error_schema = spec["components"]["schemas"]["ErrorEnvelope"]
    assert "HTTPValidationError" not in spec["components"]["schemas"]
    assert error_schema["properties"]["error"]["required"] == ["code", "message"]
    for path_item in spec["paths"].values():
        for operation in path_item.values():
            if not isinstance(operation, dict) or "422" not in operation.get("responses", {}):
                continue
            response = operation["responses"]["422"]
            assert response["description"] == "请求参数不正确"
            assert response["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/ErrorEnvelope"}


def test_openapi_documents_common_error_envelopes():
    spec = create_app().openapi()
    statuses = {"400", "401", "403", "404", "409", "413", "422", "502"}
    operation = spec["paths"]["/api/video/{bvid}/formats"]["get"]
    assert statuses <= set(operation["responses"])
    for status in statuses:
        assert operation["responses"][status]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ErrorEnvelope"
        }
