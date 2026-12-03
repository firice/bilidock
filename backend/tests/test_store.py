from __future__ import annotations

from app.store import Store


def test_kv_and_prefs(tmp_path):
    store = Store(tmp_path / "test.db")
    assert store.get("missing") is None
    store.set("theme", {"dark": True})
    assert store.get("theme") == {"dark": True}
    store.delete("theme")
    assert store.get("theme") is None


def test_history(tmp_path):
    store = Store(tmp_path / "test.db")
    store.put_history(
        {
            "bvid": "BV1xx411c7mD",
            "cid": 1,
            "title": "测试视频",
            "cover": "/img?u=x",
            "owner_name": "UP",
            "owner_mid": 2,
            "duration": 100,
            "progress": 30,
        }
    )
    items = store.list_history()
    assert len(items) == 1
    assert items[0]["title"] == "测试视频"
    assert items[0]["progress"] == 30
    store.put_history(
        {
            "bvid": "BV1xx411c7mD",
            "cid": 1,
            "title": "测试视频 2",
            "cover": "",
            "owner_name": "UP",
            "owner_mid": 2,
            "duration": 100,
            "progress": 50,
        }
    )
    items = store.list_history()
    assert len(items) == 1
    assert items[0]["progress"] == 50
    assert items[0]["title"] == "测试视频 2"
    store.delete_history("BV1xx411c7mD")
    assert store.list_history() == []


def test_favorites(tmp_path):
    store = Store(tmp_path / "test.db")
    store.add_favorite({"bvid": "BV1xx411c7mD", "title": "收藏", "cover": "", "duration": 10})
    assert len(store.list_favorites()) == 1
    store.remove_favorite("BV1xx411c7mD")
    assert store.list_favorites() == []


def test_jobs(tmp_path):
    store = Store(tmp_path / "test.db")
    store.create_job({"id": "abc", "kind": "asr", "payload": {"bvid": "BV1"}})
    assert store.get_job("abc")["status"] == "queued"
    store.update_job("abc", status="running", progress=0.5, stage="识别")
    fetched = store.get_job("abc")
    assert fetched["progress"] == 0.5
    assert fetched["stage"] == "识别"
    assert len(store.list_jobs(kind="asr")) == 1
    assert store.list_jobs(kind="download") == []
    store.fail_interrupted_jobs()
    assert store.get_job("abc")["status"] == "error"
    store.delete_job("abc")
    assert store.get_job("abc") is None
