from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
    bvid TEXT NOT NULL,
    cid INTEGER NOT NULL,
    title TEXT NOT NULL,
    cover TEXT,
    owner_name TEXT,
    owner_mid INTEGER,
    page INTEGER DEFAULT 1,
    ep TEXT,
    bangumi INTEGER DEFAULT 0,
    duration INTEGER DEFAULT 0,
    progress REAL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (bvid, cid)
);
CREATE TABLE IF NOT EXISTS favorites (
    bvid TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    cover TEXT,
    owner_name TEXT,
    duration INTEGER DEFAULT 0,
    ep TEXT,
    bangumi INTEGER DEFAULT 0,
    meta TEXT,
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS playlist_items (
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    bvid TEXT NOT NULL,
    cid INTEGER NOT NULL DEFAULT 0,
    ep TEXT,
    bangumi INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    cover TEXT,
    owner_name TEXT,
    owner_mid INTEGER,
    duration INTEGER NOT NULL DEFAULT 0,
    meta TEXT,
    added_at REAL NOT NULL,
    PRIMARY KEY (playlist_id, bvid, cid, ep)
);
CREATE INDEX IF NOT EXISTS idx_playlist_items_added ON playlist_items(playlist_id, added_at DESC);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    stage TEXT,
    message TEXT,
    progress REAL DEFAULT 0,
    payload TEXT,
    result TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_kind_created ON jobs(kind, created_at DESC);
"""


def now() -> float:
    return time.time()


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._local = threading.local()
        self._init_lock = threading.Lock()
        self._initialized = False
        self.ensure_schema()

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn

    def ensure_schema(self) -> None:
        with self._init_lock:
            if self._initialized:
                return
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            conn = self._conn()
            conn.executescript(SCHEMA)
            self._migrate(conn)
            conn.commit()
            self._initialized = True

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:

        columns = {row["name"] for row in conn.execute("PRAGMA table_info(history)").fetchall()}
        if "page" not in columns:
            conn.execute("ALTER TABLE history ADD COLUMN page INTEGER DEFAULT 1")
        if "ep" not in columns:
            conn.execute("ALTER TABLE history ADD COLUMN ep TEXT")
        if "bangumi" not in columns:
            conn.execute("ALTER TABLE history ADD COLUMN bangumi INTEGER DEFAULT 0")
        favorite_columns = {row["name"] for row in conn.execute("PRAGMA table_info(favorites)").fetchall()}
        if "ep" not in favorite_columns:
            conn.execute("ALTER TABLE favorites ADD COLUMN ep TEXT")
        if "bangumi" not in favorite_columns:
            conn.execute("ALTER TABLE favorites ADD COLUMN bangumi INTEGER DEFAULT 0")

    def get(self, key: str, default: Any = None) -> Any:
        row = self._conn().execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return default

    def set(self, key: str, value: Any) -> None:
        conn = self._conn()
        conn.execute(
            "INSERT INTO kv(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), now()),
        )
        conn.commit()

    def delete(self, key: str) -> None:
        conn = self._conn()
        conn.execute("DELETE FROM kv WHERE key=?", (key,))
        conn.commit()

    _COUNTABLE = ("history", "favorites", "jobs")

    def count(self, table: str) -> int:
        if table not in self._COUNTABLE:
            raise ValueError(f"cannot count table {table!r}")
        row = self._conn().execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        return int(row[0]) if row else 0

    def list_search_history(self, limit: int = 20) -> list[dict[str, Any]]:
        items = self.get("search_history") or []
        return items[:limit] if isinstance(items, list) else []

    def record_search(self, query: str, video_type: str = "video", limit: int = 20) -> list[dict[str, Any]]:
        query = (query or "").strip()
        if not query:
            return self.list_search_history(limit)
        items = [item for item in self.list_search_history(limit=200) if item.get("q") != query]
        items.insert(0, {"q": query, "type": video_type or "video", "at": now()})
        items = items[:limit]
        self.set("search_history", items)
        return items

    def clear_search_history(self) -> int:
        items = self.list_search_history(limit=1000)
        self.delete("search_history")
        return len(items)

    def clear_favorites(self) -> None:
        conn = self._conn()
        conn.execute("DELETE FROM favorites")
        conn.commit()

    def clear_jobs(self, kind: str | None = None) -> int:
        conn = self._conn()
        sql = "DELETE FROM jobs WHERE kind=?" if kind else "DELETE FROM jobs"
        cur = conn.execute(sql, (kind,) if kind else ())
        conn.commit()
        return int(cur.rowcount or 0)

    def put_history(self, item: dict[str, Any]) -> None:
        conn = self._conn()
        conn.execute(
            """
            INSERT INTO history(bvid, cid, title, cover, owner_name, owner_mid, page, ep, bangumi, duration, progress, updated_at)
            VALUES(:bvid, :cid, :title, :cover, :owner_name, :owner_mid, :page, :ep, :bangumi, :duration, :progress, :updated_at)
            ON CONFLICT(bvid, cid) DO UPDATE SET
                title=excluded.title, cover=excluded.cover, owner_name=excluded.owner_name,
                owner_mid=excluded.owner_mid, page=excluded.page, ep=excluded.ep, bangumi=excluded.bangumi,
                duration=excluded.duration, progress=excluded.progress, updated_at=excluded.updated_at
            """,
            {
                "bvid": item["bvid"],
                "cid": int(item.get("cid") or 0),
                "title": item.get("title") or item["bvid"],
                "cover": item.get("cover"),
                "owner_name": item.get("owner_name"),
                "owner_mid": item.get("owner_mid"),
                "page": int(item.get("page") or 1),
                "ep": item.get("ep"),
                "bangumi": bool(item.get("bangumi")),
                "duration": int(item.get("duration") or 0),
                "progress": float(item.get("progress") or 0),
                "updated_at": now(),
            },
        )
        conn.commit()

    def list_history(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._conn().execute("SELECT * FROM history ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def delete_history(self, bvid: str | None = None) -> None:
        conn = self._conn()
        if bvid:
            conn.execute("DELETE FROM history WHERE bvid=?", (bvid,))
        else:
            conn.execute("DELETE FROM history")
        conn.commit()

    def add_favorite(self, item: dict[str, Any]) -> None:
        conn = self._conn()
        conn.execute(
            """
            INSERT INTO favorites(bvid, title, cover, owner_name, duration, meta, added_at)
            VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(bvid) DO UPDATE SET title=excluded.title, cover=excluded.cover,
                owner_name=excluded.owner_name, duration=excluded.duration, meta=excluded.meta
            """,
            (
                item["bvid"],
                item.get("title") or item["bvid"],
                item.get("cover"),
                item.get("owner_name"),
                int(item.get("duration") or 0),
                json.dumps(item.get("meta") or {}, ensure_ascii=False),
                now(),
            ),
        )
        conn.commit()

    def remove_favorite(self, bvid: str) -> None:
        conn = self._conn()
        conn.execute("DELETE FROM favorites WHERE bvid=?", (bvid,))
        conn.commit()

    def is_favorite(self, bvid: str) -> bool:
        return self._conn().execute("SELECT 1 FROM favorites WHERE bvid=?", (bvid,)).fetchone() is not None

    def list_favorites(self) -> list[dict[str, Any]]:
        rows = self._conn().execute("SELECT * FROM favorites ORDER BY added_at DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["meta"] = json.loads(d.get("meta") or "{}")
            out.append(d)
        return out

    def create_playlist(self, name: str, is_default: bool = False) -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise ValueError("playlist name is required")
        conn = self._conn()
        ts = now()
        if is_default:
            conn.execute("UPDATE playlists SET is_default=0")
        cur = conn.execute(
            "INSERT INTO playlists(name, is_default, created_at, updated_at) VALUES(?,?,?,?)",
            (name, 1 if is_default else 0, ts, ts),
        )
        conn.commit()
        return self.get_playlist(int(cur.lastrowid))

    def list_playlists(self) -> list[dict[str, Any]]:
        conn = self._conn()
        rows = conn.execute("SELECT * FROM playlists ORDER BY is_default DESC, updated_at DESC, id ASC").fetchall()
        if not rows:
            self.create_playlist("我的播放列表", True)
            rows = conn.execute("SELECT * FROM playlists ORDER BY is_default DESC, updated_at DESC, id ASC").fetchall()
        return [dict(row) for row in rows]

    def get_playlist(self, playlist_id: int) -> dict[str, Any] | None:
        row = self._conn().execute("SELECT * FROM playlists WHERE id=?", (playlist_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["items"] = self.list_playlist_items(playlist_id)
        return item

    def update_playlist(
        self, playlist_id: int, name: str | None = None, is_default: bool | None = None
    ) -> dict[str, Any] | None:
        conn = self._conn()
        if not conn.execute("SELECT 1 FROM playlists WHERE id=?", (playlist_id,)).fetchone():
            return None
        fields = []
        values: list[Any] = []
        if name is not None:
            name = name.strip()
            if not name:
                raise ValueError("playlist name is required")
            fields.append("name=?")
            values.append(name)
        if is_default is not None:
            if is_default:
                conn.execute("UPDATE playlists SET is_default=0")
            fields.append("is_default=?")
            values.append(1 if is_default else 0)
        fields.append("updated_at=?")
        values.extend([now(), playlist_id])
        conn.execute(f"UPDATE playlists SET {', '.join(fields)} WHERE id=?", values)
        conn.commit()
        return self.get_playlist(playlist_id)

    def delete_playlist(self, playlist_id: int) -> bool:
        conn = self._conn()
        cur = conn.execute("DELETE FROM playlists WHERE id=?", (playlist_id,))
        conn.commit()
        return bool(cur.rowcount)

    def add_playlist_item(self, playlist_id: int, item: dict[str, Any]) -> dict[str, Any]:
        conn = self._conn()
        if not conn.execute("SELECT 1 FROM playlists WHERE id=?", (playlist_id,)).fetchone():
            raise KeyError("playlist not found")
        ep = item.get("ep")
        cid = int(item.get("cid") or 0)
        conn.execute(
            """INSERT INTO playlist_items(playlist_id,bvid,cid,ep,bangumi,title,cover,owner_name,owner_mid,duration,meta,added_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(playlist_id,bvid,cid,ep) DO UPDATE SET title=excluded.title,cover=excluded.cover,
            owner_name=excluded.owner_name,owner_mid=excluded.owner_mid,duration=excluded.duration,bangumi=excluded.bangumi,meta=excluded.meta""",
            (
                playlist_id,
                item["bvid"],
                cid,
                ep,
                1 if item.get("bangumi") else 0,
                item.get("title") or item["bvid"],
                item.get("cover"),
                item.get("owner_name"),
                item.get("owner_mid"),
                int(item.get("duration") or 0),
                json.dumps(item.get("meta") or {}, ensure_ascii=False),
                now(),
            ),
        )
        conn.execute("UPDATE playlists SET updated_at=? WHERE id=?", (now(), playlist_id))
        conn.commit()
        row = conn.execute(
            "SELECT * FROM playlist_items WHERE playlist_id=? AND bvid=? AND cid=? AND ep IS ?",
            (playlist_id, item["bvid"], cid, ep),
        ).fetchone()
        result = dict(row)
        result["meta"] = json.loads(result.get("meta") or "{}")
        return result

    def list_playlist_items(self, playlist_id: int) -> list[dict[str, Any]]:
        rows = (
            self._conn()
            .execute("SELECT * FROM playlist_items WHERE playlist_id=? ORDER BY added_at DESC", (playlist_id,))
            .fetchall()
        )
        out = []
        for row in rows:
            item = dict(row)
            item["meta"] = json.loads(item.get("meta") or "{}")
            out.append(item)
        return out

    def remove_playlist_item(self, playlist_id: int, bvid: str, cid: int = 0, ep: str | None = None) -> bool:
        conn = self._conn()
        cur = conn.execute(
            "DELETE FROM playlist_items WHERE playlist_id=? AND bvid=? AND cid=? AND ep IS ?",
            (playlist_id, bvid, cid, ep),
        )
        conn.commit()
        return bool(cur.rowcount)

    def create_job(self, job: dict[str, Any]) -> None:
        conn = self._conn()
        conn.execute(
            """
            INSERT INTO jobs(id, kind, status, stage, message, progress, payload, result, error, created_at, updated_at)
            VALUES(:id, :kind, :status, :stage, :message, :progress, :payload, :result, :error, :created_at, :updated_at)
            """,
            {
                "id": job["id"],
                "kind": job["kind"],
                "status": job.get("status", "queued"),
                "stage": job.get("stage", ""),
                "message": job.get("message", ""),
                "progress": float(job.get("progress") or 0),
                "payload": json.dumps(job.get("payload") or {}, ensure_ascii=False),
                "result": json.dumps(job.get("result") or {}, ensure_ascii=False),
                "error": job.get("error"),
                "created_at": job.get("created_at") or now(),
                "updated_at": now(),
            },
        )
        conn.commit()

    def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        if "payload" in fields and not isinstance(fields["payload"], str):
            fields["payload"] = json.dumps(fields["payload"], ensure_ascii=False)
        if "result" in fields and not isinstance(fields["result"], str):
            fields["result"] = json.dumps(fields["result"], ensure_ascii=False)
        fields["updated_at"] = now()
        sets = ", ".join(f"{k}=?" for k in fields)
        conn = self._conn()
        conn.execute(f"UPDATE jobs SET {sets} WHERE id=?", (*fields.values(), job_id))
        conn.commit()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        row = self._conn().execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._decode_job(row) if row else None

    def list_jobs(self, kind: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if kind:
            rows = (
                self._conn()
                .execute("SELECT * FROM jobs WHERE kind=? ORDER BY created_at DESC LIMIT ?", (kind, limit))
                .fetchall()
            )
        else:
            rows = self._conn().execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._decode_job(r) for r in rows]

    def delete_job(self, job_id: str) -> None:
        conn = self._conn()
        conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        conn.commit()

    def fail_interrupted_jobs(self) -> None:
        conn = self._conn()
        conn.execute(
            "UPDATE jobs SET status='error', error='interrupted by restart', updated_at=? "
            "WHERE status IN ('queued','running')",
            (now(),),
        )
        conn.commit()

    @staticmethod
    def _decode_job(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for key in ("payload", "result"):
            try:
                d[key] = json.loads(d.get(key) or "{}")
            except json.JSONDecodeError:
                d[key] = {}
        return d


_store: Store | None = None


def get_store(settings) -> Store:
    global _store
    if _store is None:
        _store = Store(settings.database_path)
    return _store
