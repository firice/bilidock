from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..config import Settings
from ..store import Store
from .system_api import DEFAULT_PREFS

router = APIRouter(prefix="/api", tags=["maintenance"])

MEDIA_SUFFIXES = {".mp4", ".m4a", ".mp3", ".flv", ".webm", ".mkv", ".ts", ".aac"}


EXPORT_SUFFIXES = {".ass", ".srt", ".vtt", ".lrc", ".json", ".txt", ".nfo", ".part"}
DOWNLOAD_SUFFIXES = MEDIA_SUFFIXES | EXPORT_SUFFIXES


def _download_files(root: Path) -> list[Path]:

    if not root.exists():
        return []
    return [
        item
        for item in sorted(root.rglob("*"), reverse=True)
        if item.is_file() and item.suffix.lower() in DOWNLOAD_SUFFIXES
    ]


SCOPES: dict[str, dict[str, str]] = {
    "history": {"label": "观看历史", "hint": "继续观看与播放进度"},
    "search": {"label": "搜索历史", "hint": "搜索页记录的关键词"},
    "favorites": {"label": "本地收藏", "hint": "收藏/稍后看（不会影响 B 站账号的收藏夹）"},
    "downloads": {"label": "下载文件", "hint": "已下载的媒体文件与导出的弹幕/字幕"},
    "subtitles": {"label": "转写字幕", "hint": "ASR 生成的字幕与导出的字幕文件"},
    "jobs": {"label": "任务记录", "hint": "下载与转写任务的历史条目"},
    "cache": {"label": "临时缓存", "hint": "上传暂存、抽音中间文件与缓存目录"},
}

ALL_SCOPES = tuple(SCOPES)


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _store(request: Request) -> Store:
    return request.app.state.store


def _dir_stats(path: Path) -> dict[str, int]:
    files = 0
    size = 0
    if not path.exists():
        return {"files": 0, "bytes": 0}
    for item in path.rglob("*"):
        if not item.is_file():
            continue
        files += 1
        try:
            size += item.stat().st_size
        except OSError:
            pass
    return {"files": files, "bytes": size}


def _remove_files(path: Path) -> int:

    if not path.exists():
        return 0
    removed = 0
    for item in sorted(path.rglob("*"), reverse=True):
        if item.is_file():
            try:
                item.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def _storage_items(request: Request) -> list[dict[str, Any]]:
    settings = _settings(request)
    store = _store(request)
    download_files = _download_files(Path(settings.download_dir))
    downloads = {
        "files": len(download_files),
        "bytes": sum(f.stat().st_size for f in download_files if f.exists()),
    }
    subtitles = _dir_stats(Path(settings.subtitle_dir))
    tmp = _dir_stats(Path(settings.tmp_dir))
    cache = _dir_stats(Path(settings.cache_dir))
    counts = {
        "history": store.count("history"),
        "search": len(store.list_search_history(limit=1000)),
        "favorites": store.count("favorites"),
        "jobs": store.count("jobs"),
        "downloads": downloads["files"],
        "subtitles": subtitles["files"],
        "cache": tmp["files"] + cache["files"],
    }
    sizes = {
        "downloads": downloads["bytes"],
        "subtitles": subtitles["bytes"],
        "cache": tmp["bytes"] + cache["bytes"],
    }
    items = []
    for scope in ALL_SCOPES:
        meta = SCOPES[scope]
        items.append(
            {
                "id": scope,
                "label": meta["label"],
                "hint": meta["hint"],
                "count": counts.get(scope, 0),
                "bytes": sizes.get(scope),
                "clearable": True,
            }
        )
    return items


def _clear_scope(request: Request, scope: str) -> int:
    settings = _settings(request)
    store = _store(request)
    if scope == "history":
        removed = store.count("history")
        store.delete_history()
        return removed
    if scope == "search":
        return store.clear_search_history()
    if scope == "favorites":
        removed = store.count("favorites")
        store.clear_favorites()
        return removed
    if scope == "jobs":
        return store.clear_jobs()
    if scope == "downloads":
        removed = 0
        for item in _download_files(Path(settings.download_dir)):
            try:
                item.unlink()
                removed += 1
            except OSError:
                pass
        return removed
    if scope == "subtitles":
        return _remove_files(Path(settings.subtitle_dir))
    if scope == "cache":
        return _remove_files(Path(settings.tmp_dir)) + _remove_files(Path(settings.cache_dir))
    raise HTTPException(status_code=400, detail={"code": "unknown_scope", "message": f"未知的清理范围: {scope}"})


class ClearPayload(BaseModel):
    scopes: list[str] = Field(default_factory=list)


class FactoryResetPayload(BaseModel):
    keep_downloads: bool = False
    keep_login: bool = False


@router.get("/system/storage")
async def storage(request: Request):
    settings = _settings(request)
    items = _storage_items(request)
    data_dir = Path(settings.data_dir).resolve()
    db = Path(settings.database_path).resolve() if settings.database_path else None
    total = _dir_stats(data_dir)["bytes"]
    return {
        "dataDir": str(data_dir),
        "database": {
            "path": str(db) if db else None,
            "bytes": db.stat().st_size if db and db.exists() else 0,
        },
        "totalBytes": total,
        "freeBytes": _free_bytes(data_dir),
        "items": items,
    }


def _free_bytes(path: Path) -> int:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 0


@router.post("/system/clear")
async def clear(request: Request, payload: ClearPayload):
    scopes = [s for s in payload.scopes if s]
    if not scopes:
        raise HTTPException(status_code=400, detail={"code": "no_scope", "message": "请至少选择一个清理范围"})
    if "all" in scopes:
        scopes = list(ALL_SCOPES)
    unknown = [s for s in scopes if s not in SCOPES]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail={"code": "unknown_scope", "message": f"未知的清理范围: {', '.join(unknown)}"},
        )
    cleared = {scope: _clear_scope(request, scope) for scope in dict.fromkeys(scopes)}
    total = sum(cleared.values())
    return {
        "ok": True,
        "cleared": cleared,
        "total": total,
        "message": f"已清理 {total} 项",
        "items": _storage_items(request),
    }


@router.post("/system/reset-settings", description="一键重置：只把偏好设置恢复默认，账号与本地数据都保留。")
async def reset_settings(request: Request):

    _store(request).delete("prefs")
    return {"ok": True, "prefs": dict(DEFAULT_PREFS), "message": "设置已恢复默认"}


@router.post("/system/reset-webview", description="清掉 B 站登录态与设备指纹（前端会同时清空本地存储）。")
async def reset_webview(request: Request):

    client = request.app.state.bili
    store = _store(request)
    client.clear_user_cookies()
    store.delete("auth_cookies")
    return {"ok": True, "loggedIn": False, "message": "登录态已重置"}


@router.post("/system/factory-reset", description="恢复出厂：清空全部本地数据、设置与登录态（默认连下载文件一起删）。")
async def factory_reset(request: Request, payload: FactoryResetPayload | None = None):

    options = payload or FactoryResetPayload()
    settings = _settings(request)
    store = _store(request)
    scopes = [s for s in ALL_SCOPES if options.keep_downloads is False or s != "downloads"]
    cleared = {scope: _clear_scope(request, scope) for scope in scopes}
    store.delete("prefs")
    if not options.keep_login:
        request.app.state.bili.clear_user_cookies()
        store.delete("auth_cookies")
    return {
        "ok": True,
        "cleared": cleared,
        "total": sum(cleared.values()),
        "dataDir": str(Path(settings.data_dir)),
        "message": "已恢复出厂设置",
    }


class SearchHistoryPayload(BaseModel):
    q: str
    type: str = "video"


@router.get("/search/history")
async def search_history(request: Request, limit: int = 20):
    return {"items": _store(request).list_search_history(limit=max(1, min(limit, 200)))}


@router.post("/search/history")
async def record_search(request: Request, payload: SearchHistoryPayload):
    query = payload.q.strip()
    if not query:
        return {"items": _store(request).list_search_history()}
    _store(request).record_search(query, payload.type or "video")
    return {"items": _store(request).list_search_history()}


@router.delete("/search/history")
async def clear_search_history(request: Request):
    removed = _store(request).clear_search_history()
    return {"ok": True, "removed": removed}
