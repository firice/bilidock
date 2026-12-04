from __future__ import annotations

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


def _trim(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": job["id"],
        "kind": job["kind"],
        "status": job["status"],
        "stage": job.get("stage"),
        "message": job.get("message"),
        "progress": job.get("progress"),
        "payload": job.get("payload"),
        "result": job.get("result"),
        "error": error_summary(job.get("error")),
        "createdAt": job.get("created_at"),
        "updatedAt": job.get("updated_at"),
    }


@router.get("/jobs")
async def list_jobs(request: Request, limit: int = Query(50, ge=1, le=200)):
    jobs = request.app.state.store.list_jobs("download", limit)
    items = []
    for job in jobs:
        item = _trim(job)
        if job.get("status") == "done" and job.get("result", {}).get("path"):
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
    except (ValueError, OSError):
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
    except (ValueError, OSError):
        pass
    store.delete_job(job_id)
    return {"ok": True}
