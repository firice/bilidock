from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(app):

    return TestClient(app)


def test_swagger_ui_uses_local_assets(client: TestClient):
    response = client.get("/docs")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]

    body = response.text
    assert '<meta charset="utf-8">' in body
    assert '<html lang="zh-CN">' in body
    assert "/static/swagger/swagger-ui-bundle.js" in body
    assert "/static/swagger/swagger-ui.css" in body

    assert "cdn.jsdelivr.net" not in body
    assert "fastapi.tiangolo.com" not in body
    assert "validator.swagger.io" not in body
    assert "http://" not in body
    assert "https://" not in body


def test_swagger_static_assets_are_served(client: TestClient):
    css = client.get("/static/swagger/swagger-ui.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    assert ".swagger-ui" in css.text

    js = client.get("/static/swagger/swagger-ui-bundle.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    assert len(js.content) > 100_000


def test_api_docs_page_is_dark_offline_and_charset_aware(client: TestClient):
    response = client.get("/api-docs")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]

    body = response.text
    assert '<meta charset="utf-8">' in body
    assert 'lang="zh-CN"' in body

    assert "/api/search" in body
    assert "/api/video/{bvid}/formats" in body

    assert 'href="/docs"' in body
    assert 'href="/openapi.json"' in body
    assert 'href="/api/agent/manifest"' in body
    assert 'id="q"' in body

    assert "cdn.jsdelivr" not in body
    assert "http://" not in body
    assert "https://" not in body
    assert "<script src=" not in body


def test_openapi_json_declares_utf8_charset(client: TestClient):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json; charset=utf-8"

    spec = response.json()
    assert spec["openapi"].startswith("3.0.")
    assert "/api/search" in spec["paths"]


def test_api_reference_lists_every_openapi_path(client: TestClient):
    doc_path = Path(__file__).resolve().parents[2] / "docs" / "api.md"
    lines = doc_path.read_text(encoding="utf-8").splitlines()
    index_start = lines.index("## 完整路由索引")
    route_lines = lines[index_start:]
    missing = []
    for path, item in client.app.openapi()["paths"].items():
        line = next((line for line in route_lines if line.lstrip().startswith("- `") and f"{path}`" in line), "")
        for method in item:
            if isinstance(item[method], dict) and method.upper() not in line:
                missing.append(f"{method.upper()} {path}")
    assert not missing, f"API 文档缺少 OpenAPI method/path: {missing}"


def test_agent_manifest_is_utf8_json(client: TestClient):
    response = client.get("/api/agent/manifest")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert response.json()["openapi"] == "/openapi.json"


def test_redoc_redirects_to_offline_page(client: TestClient):
    response = client.get("/redoc", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/api-docs"
