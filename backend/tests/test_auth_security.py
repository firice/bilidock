from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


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


def test_live_websocket_rejects_missing_session(app, settings):
    settings.auth_disabled = False
    client = TestClient(app)
    try:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws/live/123"):
                pass
        assert exc_info.value.code == 1008
    finally:
        client.close()
