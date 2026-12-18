from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection
from starlette.websockets import WebSocketDisconnect

from app.auth import request_origin


@pytest.mark.asyncio
async def test_factory_reset_requires_session_and_csrf(api, app, settings):
    settings.auth_disabled = False
    settings.app_token = "unit-app-token"

    bootstrap = await api.get("/api/auth/bootstrap")
    assert bootstrap.status_code == 200
    csrf = bootstrap.json()["csrfToken"]
    assert settings.app_token not in bootstrap.text

    denied = await api.post("/api/system/factory-reset", json={})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "csrf_origin_missing"

    login = await api.post(
        "/api/auth/session",
        headers={
            "Origin": "http://bilidock.test",
            "X-CSRF-Token": csrf,
            "X-BiliDock-App-Token": settings.app_token,
        },
    )
    assert login.status_code == 200
    session_csrf = login.json()["csrfToken"]

    allowed = await api.post(
        "/api/system/factory-reset",
        json={"keep_downloads": True},
        headers={"Origin": "http://bilidock.test", "X-CSRF-Token": session_csrf},
    )
    assert allowed.status_code == 200
    assert allowed.json()["ok"] is True


@pytest.mark.asyncio
async def test_bootstrap_does_not_reflect_supplied_csrf_cookie(api, settings):
    settings.auth_disabled = False
    settings.app_token = "unit-app-token"
    attacker_token = "attacker; Path=/evil"

    response = await api.get(
        "/api/auth/bootstrap",
        headers={"Cookie": f"bilidock_csrf={attacker_token}"},
    )

    assert response.status_code == 200
    csrf_token = response.json()["csrfToken"]
    cookies = ";".join(response.headers.get_list("set-cookie"))
    assert csrf_token != attacker_token
    assert "attacker" not in cookies
    assert csrf_token in cookies


@pytest.mark.asyncio
async def test_bootstrap_keeps_existing_session(api, settings):
    settings.auth_disabled = False
    first = await api.get("/api/auth/bootstrap")
    first_session = api.cookies.get("bilidock_session")
    second = await api.get("/api/auth/bootstrap")
    assert first.status_code == second.status_code == 200
    assert api.cookies.get("bilidock_session") == first_session
    assert second.json()["csrfToken"] == first.json()["csrfToken"]


@pytest.mark.asyncio
async def test_signed_media_and_cast_urls_do_not_require_browser_session(api, app, settings):
    settings.auth_disabled = False
    settings.app_token = "unit-app-token"

    image = await api.get("/img", params={"u": "bad", "sig": "bad"})
    assert image.status_code == 400
    assert image.json()["error"]["code"] == "bad_token"

    cast = await api.get("/api/cast/BV1xx411c7mD.1.80/index.m3u8", params={"sig": "wrong"})
    assert cast.status_code == 403
    assert cast.json()["error"]["code"] == "cast_denied"


@pytest.mark.asyncio
async def test_agent_api_accepts_app_token_without_session_or_csrf(api, settings):
    settings.auth_disabled = False
    settings.app_token = "unit-app-token"

    denied = await api.get("/api/agent/manifest")
    assert denied.status_code == 401

    allowed = await api.get(
        "/api/agent/manifest",
        headers={"X-BiliDock-App-Token": settings.app_token},
    )
    assert allowed.status_code == 200
    assert allowed.json()["auth"]["type"] == "app-token-or-session"

    changed = await api.put(
        "/api/settings",
        json={"quality": 80},
        headers={"X-BiliDock-App-Token": settings.app_token},
    )
    assert changed.status_code == 200


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_live_websocket_accepts_same_origin_session(app, settings, monkeypatch, scheme):
    settings.auth_disabled = False
    settings.trust_proxy_headers = True
    client = TestClient(app)

    async def fail_upstream(*_args, **_kwargs):
        raise RuntimeError("upstream test stub")

    monkeypatch.setattr("app.routers.live_ws.live_service.get_danmu_info", fail_upstream)
    try:
        bootstrap = client.get("/api/auth/bootstrap")
        assert bootstrap.status_code == 200
        with client.websocket_connect(
            "/ws/live/123",
            headers={
                "Origin": f"{scheme}://localhost:3090",
                "Host": "localhost:3090",
                "X-Forwarded-Proto": scheme,
                "X-Forwarded-Host": "localhost:3090",
            },
        ) as websocket:
            assert websocket.receive_json() == {"type": "error", "message": "无法连接直播弹幕: upstream test stub"}
    finally:
        client.close()


def test_live_websocket_still_rejects_missing_session(app, settings):
    settings.auth_disabled = False
    client = TestClient(app)
    try:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws/live/123", headers={"Origin": "http://testserver"}):
                pass
        assert exc_info.value.code == 1008
    finally:
        client.close()


def test_live_websocket_rejects_cross_origin_with_valid_session(app, settings):
    settings.auth_disabled = False
    client = TestClient(app)
    try:
        bootstrap = client.get("/api/auth/bootstrap")
        assert bootstrap.status_code == 200
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws/live/123", headers={"Origin": "http://attacker.test"}):
                pass
        assert exc_info.value.code == 1008
    finally:
        client.close()


def test_live_websocket_rejects_missing_origin_with_valid_session(app, settings):
    settings.auth_disabled = False
    client = TestClient(app)
    try:
        bootstrap = client.get("/api/auth/bootstrap")
        assert bootstrap.status_code == 200
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws/live/123"):
                pass
        assert exc_info.value.code == 1008
    finally:
        client.close()


@pytest.mark.parametrize(("scheme", "expected"), [("ws", "http"), ("wss", "https")])
def test_request_origin_maps_websocket_scheme_to_http_origin(settings, scheme, expected):
    scope = {
        "type": "websocket",
        "scheme": scheme,
        "server": ("localhost", 3090),
        "client": ("127.0.0.1", 53000),
        "headers": [(b"host", b"localhost:3090")],
        "path": "/ws/live/123",
        "raw_path": b"/ws/live/123",
        "query_string": b"",
        "root_path": "",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
    }
    websocket = HTTPConnection(scope)
    assert request_origin(websocket, settings) == f"{expected}://localhost:3090"
