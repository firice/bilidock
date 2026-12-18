from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import httpx
import pytest

os.environ.setdefault("BILIDOCK_DATA_DIR", tempfile.mkdtemp(prefix="bilidock-test-"))
os.environ.setdefault("BILIDOCK_ASR_PROVIDER", "none")

os.environ.setdefault("BILIDOCK_SIZE_PROBE", "0")

from app.config import Settings
from app.downloads import Downloads
from app.jobs import JobManager
from app.main import create_app
from app.media_token import image_proxied
from app.store import Store


class FakeBili:
    def __init__(self, settings: Settings, store: Store):
        self.settings = settings
        self.store = store
        self.logged_in = False
        self.user_cookies: dict[str, str] = {}
        self.device_cookies: dict[str, str] = {"buvid3": "fake-buvid"}
        self.closed = False

    async def account_info(self) -> dict[str, Any]:
        if not self.logged_in:
            return {"loggedIn": False}
        return {
            "loggedIn": True,
            "mid": 42,
            "name": "tester",
            "avatar": image_proxied("https://i0.hdslb.com/tester.jpg", self.settings.secret_key),
        }

    def set_user_cookies(self, cookies: dict[str, str]) -> None:
        self.user_cookies = dict(cookies)
        self.logged_in = bool(cookies.get("SESSDATA"))

    def clear_user_cookies(self) -> None:
        self.user_cookies = {}
        self.logged_in = False

    async def close(self) -> None:
        self.closed = True


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    settings = Settings(
        data_dir=tmp_path / "data",
        secret_key="unit-test-secret",
        asr_provider="none",
        auth_disabled=True,
    )
    settings.ensure_dirs()
    return settings


@pytest.fixture()
def store(settings: Settings) -> Store:
    return Store(settings.database_path)


@pytest.fixture()
def fake_bili(settings: Settings, store: Store) -> FakeBili:
    return FakeBili(settings, store)


@pytest.fixture()
def app(settings: Settings, store: Store, fake_bili: FakeBili):
    application = create_app()
    application.state.settings = settings
    application.state.store = store
    application.state.bili = fake_bili
    application.state.jobs = JobManager(store, max_workers=1)
    application.state.downloads = Downloads(settings, fake_bili, store, application.state.jobs)
    application.state.asr = None
    from app.cast import CastService

    application.state.cast = CastService(settings, fake_bili)
    yield application
    application.state.jobs.shutdown()


@pytest.fixture()
async def api(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://bilidock.test") as client:
        yield client
