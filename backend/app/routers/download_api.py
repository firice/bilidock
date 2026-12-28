from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..bili import playlist as playlist_service
from ..jobs import error_summary

router = APIRouter(prefix="/api/download", tags=["download"])


DOWNLOAD_TYPES = ("video", "merged", "vonly", "audio", "mixed", "hls", "subtitle", "danmaku")


class DownloadPayload(BaseModel):
    bvid: str
    cid: int = 0
    qn: int = 120
    audioQn: int = 0
    type: str = "video"
    title: str = ""
    page: int = 1
    ep: int = 0
    bangumi: bool = False
    epId: int = 0

    format: str = ""
    lang: str = ""
    aid: int = 0


class BatchItem(BaseModel):
    bvid: str
    cid: int = 0
    title: str = ""
    page: int = 1
    ep: int = 0
    bangumi: bool = False


class BatchPayload(BaseModel):
    items: list[BatchItem] = Field(default_factory=list)
    kind: str | None = None
    id: int | None = None
    mid: int = 0
    qn: int = 120
    audioQn: int = 0
    type: str = "video"
    limit: int = Field(30, ge=1, le=200)


BATCH_PAGE_SIZE = 20
BATCH_MAX_PAGES = 30


_BYTE_TOKEN = r"\d+(?:[.,]\d+)?\s*(?:bytes?|[kmgtpe]i?b)"
_BYTE_PAIR_RE = re.compile(rf"({_BYTE_TOKEN})\s*/\s*({_BYTE_TOKEN})", re.IGNORECASE)
_SPEED_RE = re.compile(rf"({_BYTE_TOKEN})\s*(?:/s|/秒|每秒)", re.IGNORECASE)
_MEDIA_PAIR_RE = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:秒|s)\s*/\s*(\d+(?:\.\d+)?)\s*(?:秒|s)(?![\w])",
    re.IGNORECASE,
)
_MEDIA_PERCENT_RE = re.compile(r"(?:转存|封装|处理)[^%]{0,24}(\d+(?:\.\d+)?)\s*%")
_BYTE_MULTIPLIERS = {
    "b": 1,
    "kb": 1024,
    "kib": 1024,
    "mb": 1024**2,
    "mib": 1024**2,
    "gb": 1024**3,
    "gib": 1024**3,
    "tb": 1024**4,
    "tib": 1024**4,
    "pb": 1024**5,
    "pib": 1024**5,
    "eb": 1024**6,
    "eib": 1024**6,
}


async def _playlist_page(client: Any, kind: str, mid: int, playlist_id: int, page: int) -> dict[str, Any]:
    if kind == "season":
        return await playlist_service.get_season(client, mid, playlist_id, page)
    if kind == "series":
        return await playlist_service.get_series(client, mid, playlist_id, page)
    return await playlist_service.get_fav(client, playlist_id, page)


async def _collect_playlist(
    client: Any, kind: str, mid: int, playlist_id: int, limit: int
) -> tuple[list[dict[str, Any]], int]:

    collected: list[dict[str, Any]] = []
    total = 0
    page = 1
    while len(collected) < limit and page <= BATCH_MAX_PAGES:
        data = await _playlist_page(client, kind, mid, playlist_id, page)
        entries = data.get("items") or []
        count = data.get("count")
        if isinstance(count, int) and count > total:
            total = count
        if not entries:
            break
        for item in entries:
            bvid = item.get("bvid")
            if not bvid:
                continue
            collected.append(
                {
                    "bvid": bvid,
                    "cid": item.get("cid") or 0,
                    "title": item.get("title") or "",
                    "page": 1,
                    "bangumi": bool(item.get("bangumi")),
                }
            )
            if len(collected) >= limit:
                break
        if not data.get("hasMore"):
            break
        page += 1
    if not total:
        total = len(collected)
    return collected[:limit], total


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def _progress_value(value: Any) -> float | None:
    number = _number(value)
    if number is None:
        return None
    if number > 1 and number <= 100:
        number /= 100
    return max(0.0, min(1.0, number))


def _bytes_value(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = _number(value)
        return max(0, round(number)) if number is not None else None
    text = str(value).strip().replace(",", "")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kmgtpe]?i?b|bytes?)?", text, re.IGNORECASE)
    if not match:
        return None
    try:
        number = float(match.group(1))
    except TypeError, ValueError:
        return None
    unit = (match.group(2) or "b").lower()
    multiplier = _BYTE_MULTIPLIERS.get(unit, 1)
    return max(0, round(number * multiplier))


def _metric_sources(job: dict[str, Any]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for value in (job, job.get("result"), job.get("payload")):
        if not isinstance(value, dict):
            continue
        sources.append(value)
        for nested_key in ("progress", "metrics", "stats", "download"):
            nested = value.get(nested_key)
            if isinstance(nested, dict):
                sources.append(nested)
    return sources


def _first_metric(sources: list[dict[str, Any]], keys: tuple[str, ...], parser) -> Any:
    for source in sources:
        for key in keys:
            if key in source and source[key] is not None:
                value = parser(source[key])
                if value is not None:
                    return value
    return None


def _messages(sources: list[dict[str, Any]]) -> list[str]:
    values: list[str] = []
    for source in sources:
        for key in ("message", "detail"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                values.append(value)
    return values


def _message_metrics(messages: list[str]) -> tuple[int | None, int | None, int | None, float | None, float | None]:
    downloaded: int | None = None
    total: int | None = None
    speed: int | None = None
    media_progress: float | None = None
    for message in messages:
        pair = _BYTE_PAIR_RE.search(message)
        if pair:
            downloaded = downloaded if downloaded is not None else _bytes_value(pair.group(1))
            total = total if total is not None else _bytes_value(pair.group(2))
        speed_match = _SPEED_RE.search(message)
        if speed is None and speed_match:
            speed = _bytes_value(speed_match.group(1))
        media_match = _MEDIA_PAIR_RE.search(message)
        if media_progress is None and media_match:
            elapsed = _number(media_match.group(1))
            duration = _number(media_match.group(2))
            if elapsed is not None and duration is not None and duration > 0:
                media_progress = max(0.0, min(1.0, elapsed / duration))
        percent_match = _MEDIA_PERCENT_RE.search(message)
        if media_progress is None and percent_match:
            media_progress = _progress_value(percent_match.group(1))
    return downloaded, total, speed, media_progress, None


def _trim(job: dict[str, Any]) -> dict[str, Any]:
    sources = _metric_sources(job)
    messages = _messages(sources)
    downloaded = _first_metric(
        sources,
        ("downloadedBytes", "downloaded_bytes", "bytesDownloaded", "bytes_downloaded", "downloaded"),
        _bytes_value,
    )
    total = _first_metric(
        sources,
        (
            "totalBytes",
            "total_bytes",
            "bytesTotal",
            "bytes_total",
            "expectedBytes",
            "expected_bytes",
            "contentLength",
            "content_length",
            "total",
        ),
        _bytes_value,
    )
    speed = _first_metric(
        sources,
        ("speedBytesPerSecond", "speed_bytes_per_second", "bytesPerSecond", "bytes_per_second", "speed"),
        _bytes_value,
    )
    media_progress = _first_metric(
        sources,
        ("mediaProgress", "media_progress", "mediaPercent", "media_percent"),
        _progress_value,
    )
    message_downloaded, message_total, message_speed, message_media, _ = _message_metrics(messages)
    downloaded = downloaded if downloaded is not None else message_downloaded
    total = total if total is not None else message_total
    speed = speed if speed is not None else message_speed
    media_progress = media_progress if media_progress is not None else message_media

    status = job.get("status")
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    if status == "done" and downloaded is None:
        downloaded = _bytes_value(result.get("size"))
    if status == "done" and total is None and downloaded is not None:
        total = downloaded

    progress = _progress_value(job.get("progress"))
    if status == "done":
        progress = 1.0
    elif progress is None:
        if downloaded is not None and total is not None and total > 0:
            progress = max(0.0, min(1.0, downloaded / total))
        elif media_progress is not None:
            progress = media_progress
        else:
            progress = 0.0
    if media_progress is None and total is None:
        media_progress = progress

    return {
        "id": job["id"],
        "kind": job["kind"],
        "status": status,
        "stage": job.get("stage"),
        "message": job.get("message"),
        "progress": progress,
        "downloadedBytes": downloaded,
        "totalBytes": total,
        "speedBytesPerSecond": speed,
        "mediaProgress": media_progress,
        "payload": job.get("payload"),
        "result": job.get("result"),
        "error": error_summary(job.get("error")),
        "createdAt": job.get("created_at"),
        "updatedAt": job.get("updated_at"),
    }


@router.get("/jobs")
async def list_jobs(request: Request, limit: int = Query(200, ge=1, le=200)):
    jobs = request.app.state.store.list_jobs("download", limit)
    items = []
    for job in jobs:
        item = _trim(job)
        result = job.get("result") if isinstance(job.get("result"), dict) else {}
        if job.get("status") == "done" and result.get("path"):
            item["downloadUrl"] = f"/api/download/jobs/{job['id']}/file"
        items.append(item)
    return {"items": items}


@router.get("/jobs/{job_id}")
async def get_job(request: Request, job_id: str):
    job = request.app.state.store.get_job(job_id)
    if not job or job.get("kind") != "download":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})
    item = _trim(job)
    if job.get("status") == "done":
        item["downloadUrl"] = f"/api/download/jobs/{job_id}/file"
    return item


@router.post("/jobs")
async def create_job(request: Request, payload: DownloadPayload):
    if payload.type not in DOWNLOAD_TYPES:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "bad_type",
                "message": "type 只能是 video / merged / vonly / audio / mixed / hls / subtitle / danmaku",
            },
        )
    job = request.app.state.downloads.start(payload.model_dump())
    return _trim(job)


@router.post("/batch", description="Queue downloads for a playlist/collection or an explicit list of videos.")
async def create_batch(request: Request, payload: BatchPayload):

    if payload.type not in DOWNLOAD_TYPES:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "bad_type",
                "message": "type 只能是 video / merged / vonly / audio / mixed / hls / subtitle / danmaku",
            },
        )
    items: list[dict[str, Any]] = []
    total = 0
    if payload.kind and payload.id:
        client = request.app.state.bili
        if payload.kind not in ("season", "series", "fav"):
            raise HTTPException(
                status_code=400, detail={"code": "bad_kind", "message": "kind 只能是 season/series/fav"}
            )
        items, total = await _collect_playlist(client, payload.kind, payload.mid, payload.id, payload.limit)
    else:
        items = [item.model_dump() for item in payload.items]
        items = items[: payload.limit]
        total = len(items)
    if not items:
        raise HTTPException(status_code=400, detail={"code": "empty", "message": "没有可下载的视频"})
    jobs = []
    for item in items:
        queued = request.app.state.downloads.start(
            {
                **item,
                "qn": payload.qn,
                "audioQn": payload.audioQn,
                "type": payload.type,
                "bangumi": bool(item.get("bangumi")),
            }
        )
        jobs.append(_trim(queued))

    return {
        "count": len(jobs),
        "total": max(total, len(jobs)),
        "truncated": max(total, len(jobs)) > len(jobs),
        "jobs": jobs,
    }


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(request: Request, job_id: str):
    job = request.app.state.store.get_job(job_id)
    if not job or job.get("kind") != "download":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})
    return {"ok": request.app.state.jobs.cancel(job_id)}


@router.get("/jobs/{job_id}/file")
async def get_file(request: Request, job_id: str):
    store = request.app.state.store
    settings = request.app.state.settings
    job = store.get_job(job_id)
    if not job or job.get("kind") != "download":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})
    if job.get("status") != "done":
        raise HTTPException(status_code=409, detail={"code": "not_ready", "message": "文件尚未生成"})
    result = job.get("result") or {}
    path = Path(result.get("path") or "")
    download_dir = Path(settings.download_dir).resolve()
    try:
        resolved = path.resolve()
        resolved.relative_to(download_dir)
    except ValueError, OSError:
        raise HTTPException(status_code=400, detail={"code": "bad_path", "message": "文件路径无效"}) from None
    if not resolved.exists():
        raise HTTPException(status_code=404, detail={"code": "missing", "message": "文件已被删除"})
    media_type = "video/mp4" if resolved.suffix == ".mp4" else "audio/mp4"
    return FileResponse(
        resolved,
        media_type=media_type,
        filename=result.get("filename") or resolved.name,
        headers={"accept-ranges": "bytes"},
    )


@router.delete("/jobs/{job_id}")
async def delete_job(request: Request, job_id: str):
    store = request.app.state.store
    job = store.get_job(job_id)
    if not job or job.get("kind") != "download":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})
    request.app.state.jobs.cancel(job_id)
    result = job.get("result") or {}
    path = Path(result.get("path") or "")
    try:
        download_dir = Path(request.app.state.settings.download_dir).resolve()
        if path.resolve().is_relative_to(download_dir):
            path.unlink(missing_ok=True)
    except ValueError, OSError:
        pass
    store.delete_job(job_id)
    return {"ok": True}
