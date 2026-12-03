from __future__ import annotations

import pytest

from app.store import Store


def _seed(store: Store) -> None:
    store.put_history({"bvid": "BV1", "cid": 1, "title": "第一个", "duration": 60, "progress": 10})
    store.put_history({"bvid": "BV2", "cid": 2, "title": "第二个", "duration": 90, "progress": 5})
    store.add_favorite({"bvid": "BV1", "title": "第一个"})
    store.record_search("原神", "video")
    store.record_search("明日方舟", "user")
    store.create_job({"id": "job-1", "kind": "download", "status": "done"})
    store.create_job({"id": "job-2", "kind": "asr", "status": "error"})


def _touch(path, name: str, payload: bytes = b"x" * 32) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / name).write_bytes(payload)


class TestStorage:
    async def test_storage_reports_counts_and_paths(self, api, store, settings):
        _seed(store)
        _touch(settings.download_dir, "a.mp4", b"0" * 1024)
        _touch(settings.subtitle_dir, "job-1.srt", b"0" * 64)
        _touch(settings.tmp_dir, "upload-1.wav", b"0" * 512)

        response = await api.get("/api/system/storage")
        assert response.status_code == 200
        data = response.json()
        items = {item["id"]: item for item in data["items"]}
        assert items["history"]["count"] == 2
        assert items["favorites"]["count"] == 1
        assert items["search"]["count"] == 2
        assert items["jobs"]["count"] == 2
        assert items["downloads"]["count"] == 1
        assert items["downloads"]["bytes"] == 1024
        assert items["subtitles"]["count"] == 1
        assert items["cache"]["bytes"] == 512
        assert data["dataDir"] == "服务端数据目录"
        assert not data["dataDir"].startswith(("/", "\\"))
        assert "/" not in data["dataDir"]
        assert data["database"]["path"] == settings.database_path.name
        assert "/" not in data["database"]["path"]
        assert data["totalBytes"] > 0
        assert data["database"]["bytes"] > 0
        for item in data["items"]:
            assert item["label"] and item["hint"] is not None

    async def test_storage_is_empty_on_fresh_instance(self, api):
        data = (await api.get("/api/system/storage")).json()
        assert all(item["count"] == 0 for item in data["items"])
        assert data["items"][0]["id"] == "history"


class TestClear:
    async def test_clear_history_only(self, api, store):
        _seed(store)
        response = await api.post("/api/system/clear", json={"scopes": ["history"]})
        assert response.status_code == 200
        data = response.json()
        assert data["cleared"] == {"history": 2}
        assert data["total"] == 2
        items = {item["id"]: item for item in data["items"]}
        assert items["history"]["count"] == 0
        assert items["favorites"]["count"] == 1

    async def test_clear_multiple_scopes(self, api, store, settings):
        _seed(store)
        _touch(settings.download_dir, "a.mp4")
        _touch(settings.download_dir, "b.ass")
        _touch(settings.download_dir, "keep.bin")
        response = await api.post("/api/system/clear", json={"scopes": ["favorites", "jobs", "downloads"]})
        data = response.json()
        assert data["cleared"]["favorites"] == 1
        assert data["cleared"]["jobs"] == 2
        assert data["cleared"]["downloads"] == 2

        assert (settings.download_dir / "keep.bin").exists()
        assert not (settings.download_dir / "a.mp4").exists()
        assert not (settings.download_dir / "b.ass").exists()

    async def test_clear_all_scope_expands(self, api, store):
        _seed(store)
        data = (await api.post("/api/system/clear", json={"scopes": ["all"]})).json()
        assert set(data["cleared"]) == {"history", "search", "favorites", "downloads", "subtitles", "jobs", "cache"}
        assert data["total"] == 2 + 2 + 1 + 2
        assert (await api.get("/api/history")).json()["items"] == []

    async def test_clear_cache_removes_tmp_files(self, api, settings):
        _touch(settings.tmp_dir, "upload-a.wav")
        _touch(settings.cache_dir, "img.bin")
        data = (await api.post("/api/system/clear", json={"scopes": ["cache"]})).json()
        assert data["cleared"]["cache"] == 2
        assert not list(settings.tmp_dir.iterdir())
        assert not list(settings.cache_dir.iterdir())

    async def test_clear_rejects_unknown_scope(self, api):
        response = await api.post("/api/system/clear", json={"scopes": ["nope"]})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "unknown_scope"

    async def test_clear_rejects_empty_scopes(self, api):
        response = await api.post("/api/system/clear", json={"scopes": []})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "no_scope"


class TestReset:
    async def test_reset_settings_restores_defaults(self, api):
        await api.put("/api/settings", json={"quality": 32, "danmaku": False, "asrLanguage": "en"})
        custom = (await api.get("/api/settings")).json()["prefs"]
        assert custom["quality"] == 32 and custom["danmaku"] is False

        data = (await api.post("/api/system/reset-settings")).json()
        assert data["ok"] is True
        assert data["prefs"]["quality"] == 120
        assert data["prefs"]["danmaku"] is True
        assert data["prefs"]["asrLanguage"] == "auto"

        restored = (await api.get("/api/settings")).json()["prefs"]
        assert restored["quality"] == 120

    async def test_reset_settings_keeps_login(self, api, fake_bili):
        fake_bili.set_user_cookies({"SESSDATA": "token"})
        await api.post("/api/system/reset-settings")
        assert fake_bili.logged_in is True

    async def test_reset_webview_clears_login(self, api, fake_bili, store):
        fake_bili.set_user_cookies({"SESSDATA": "token"})
        store.set("auth_cookies", {"SESSDATA": "token"})
        data = (await api.post("/api/system/reset-webview")).json()
        assert data["loggedIn"] is False
        assert fake_bili.logged_in is False
        assert fake_bili.user_cookies == {}
        assert store.get("auth_cookies") is None

    async def test_factory_reset_clears_everything(self, api, store, settings, fake_bili):
        _seed(store)
        _touch(settings.download_dir, "a.mp4")
        fake_bili.set_user_cookies({"SESSDATA": "token"})
        await api.put("/api/settings", json={"quality": 32})

        data = (await api.post("/api/system/factory-reset", json={})).json()
        assert data["ok"] is True
        assert data["cleared"]["downloads"] == 1
        assert fake_bili.logged_in is False
        assert store.count("history") == 0
        assert (await api.get("/api/settings")).json()["prefs"]["quality"] == 120

    async def test_factory_reset_keep_downloads(self, api, store, settings):
        _seed(store)
        _touch(settings.download_dir, "a.mp4")
        data = (await api.post("/api/system/factory-reset", json={"keep_downloads": True})).json()
        assert "downloads" not in data["cleared"]
        assert (settings.download_dir / "a.mp4").exists()
        assert store.count("history") == 0


class TestSearchHistory:
    async def test_record_and_list(self, api):
        await api.post("/api/search/history", json={"q": " 原神 ", "type": "video"})
        await api.post("/api/search/history", json={"q": "凡人修仙传", "type": "bangumi"})
        items = (await api.get("/api/search/history")).json()["items"]
        assert [item["q"] for item in items] == ["凡人修仙传", "原神"]
        assert items[0]["type"] == "bangumi"
        assert items[0]["at"] > 0

    async def test_duplicate_moves_to_front(self, api):
        for query in ("a", "b", "a"):
            await api.post("/api/search/history", json={"q": query})
        items = (await api.get("/api/search/history")).json()["items"]
        assert [item["q"] for item in items] == ["a", "b"]

    async def test_blank_query_is_ignored(self, api):
        await api.post("/api/search/history", json={"q": "   "})
        assert (await api.get("/api/search/history")).json()["items"] == []

    async def test_limit_is_capped_at_twenty(self, api):
        for index in range(30):
            await api.post("/api/search/history", json={"q": f"q{index}"})
        items = (await api.get("/api/search/history", params={"limit": 100})).json()["items"]
        assert len(items) == 20
        assert items[0]["q"] == "q29"

    async def test_clear(self, api, store):
        await api.post("/api/search/history", json={"q": "原神"})
        data = (await api.delete("/api/search/history")).json()
        assert data["removed"] == 1
        assert (await api.get("/api/search/history")).json()["items"] == []


class TestStoreHelpers:
    def test_count_rejects_unknown_table(self, store):
        with pytest.raises(ValueError):
            store.count("kv")

    def test_clear_jobs_by_kind(self, store):
        _seed(store)
        assert store.clear_jobs("asr") == 1
        remaining = store.list_jobs()
        assert [job["id"] for job in remaining] == ["job-1"]

    def test_record_search_trims_and_dedupes(self, store):
        store.record_search("  原神  ", "video")
        store.record_search("", "video")
        items = store.list_search_history()
        assert len(items) == 1
        assert items[0]["q"] == "原神"

    def test_clear_search_history_returns_count(self, store):
        store.record_search("a")
        store.record_search("b")
        assert store.clear_search_history() == 2
        assert store.list_search_history() == []
