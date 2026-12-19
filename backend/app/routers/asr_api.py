from __future__ import annotations

import asyncio
import json
import os
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .. import runtime_settings
from ..asr import llm as asr_llm
from ..asr import translate_providers as providers_mod
from ..asr.urls import normalize_openai_base_url
from ..bili import playlist as playlist_service
from ..bili import video as video_service
from ..config import Settings
from ..jobs import error_summary
from ..media_token import ALLOWED_MEDIA_HOSTS, is_allowed
from ..store import Store
from ..url_security import UnsafeUrl, validate_remote_url

router = APIRouter(prefix="/api/asr", tags=["asr"])

ALLOWED_UPLOAD_SUFFIXES = {
    ".mp3",
    ".m4a",
    ".aac",
    ".wav",
    ".flac",
    ".ogg",
    ".opus",
    ".mp4",
    ".mkv",
    ".webm",
    ".mov",
    ".flv",
}

FORMAT_MEDIA = {
    "srt": ("application/x-subrip", "srt"),
    "vtt": ("text/vtt", "vtt"),
    "ass": ("text/x-ssa", "ass"),
    "txt": ("text/plain; charset=utf-8", "txt"),
    "json": ("application/json", "json"),
}


class AsrJobPayload(BaseModel):
    source: str = "bilibili"
    url: str = ""
    bvid: str = ""
    cid: int = 0
    aid: int = 0
    title: str = ""
    page: int = 1
    duration: int = 0
    bangumi: bool = False
    language: str = "auto"
    model: str = ""
    translateTo: str = ""
    translateModel: str = ""
    summary: bool = False
    prompt: str = ""

    skipSponsor: bool = False
    skipSilence: bool = False
    silenceDb: float = -32.0
    silenceMin: float = 0.8


class OpenAiModelsPayload(BaseModel):
    baseUrl: str = ""
    apiKey: str = ""


def _store(request: Request) -> Store:
    return request.app.state.store


def _settings(request: Request) -> Settings:

    return runtime_settings.resolve(request.app.state.settings, request.app.state.store)


def _trim(job: dict[str, Any], full: bool = False) -> dict[str, Any]:
    stored_result = job.get("result") or {}
    result = stored_result
    if not full:
        result = {k: v for k, v in stored_result.items() if k not in ("segments", "translatedSegments")}
        result["hasSummary"] = bool(stored_result.get("summary"))
        result["hasSegments"] = bool(stored_result.get("segments"))
    return {
        "id": job["id"],
        "kind": job["kind"],
        "status": job["status"],
        "stage": job.get("stage"),
        "message": job.get("message"),
        "progress": job.get("progress"),
        "payload": job.get("payload"),
        "result": result,
        "error": error_summary(job.get("error")),
        "createdAt": job.get("created_at"),
        "updatedAt": job.get("updated_at"),
    }


@router.get(
    "/translate/models",
    description="返回当前翻译 provider 的可用模型；B 站 Index-Translate 从上游 /models 获取实时模型，OpenAI 兼容 provider 返回单独配置的翻译模型。",
)
async def translate_models(request: Request, refresh: bool = False):

    settings = _settings(request)
    provider = (settings.translate_provider or "bilibili").lower()
    options = providers_mod.provider_options()
    if provider in ("microsoft", "volc", "google"):
        return {
            "provider": provider,
            "base": {
                "microsoft": "edge.microsoft.com/translate",
                "volc": "translate.volcengine.com",
                "google": "translate.googleapis.com",
            }[provider],
            "live": True,
            "models": [],
            "auto": {"model": provider, "reason": "免 Key 直连通道，无需选择模型"},
            "selected": provider,
            "providers": options,
        }
    if provider == "openai":
        model = settings.translate_model
        return {
            "provider": "openai",
            "base": settings.translate_api_base or settings.openai_base_url,
            "live": True,
            "models": (
                [
                    {
                        "id": model,
                        "params": asr_llm._params_of(model),
                        "note": "OpenAI 兼容",
                        "vision": False,
                    }
                ]
                if model
                else []
            ),
            "auto": {"model": model, "reason": "使用配置的 translate_model" if model else "请配置翻译模型 ID"},
            "selected": model,
            "providers": options,
        }
    listing = await asr_llm.list_index_models(settings, force=refresh)
    models = listing["models"]
    auto_model, reason = asr_llm.pick_model(models, chars=2400, items=25)
    return {
        "provider": "bilibili",
        "base": asr_llm._base_of(settings),
        "live": bool(listing["live"]),
        "models": [{"id": m["id"], "params": m.get("params") or 0, "note": m.get("note") or ""} for m in models],
        "auto": {"model": auto_model, "reason": reason},
        "selected": settings.translate_model or "auto",
        "error": listing.get("error") or "",
        "providers": options,
    }


@router.get("/jobs")
async def list_jobs(request: Request, limit: int = Query(50, ge=1, le=200)):
    jobs = _store(request).list_jobs("asr", limit)
    return {"items": [_trim(j) for j in jobs]}


@router.post(
    "/openai/models",
    description="刷新 OpenAI 兼容服务的 /v1/models 列表；未保存的地址和 Key 只用于本次请求，不写入配置。",
)
async def openai_models(request: Request, payload: OpenAiModelsPayload | None = None):
    settings = _settings(request)
    body = payload or OpenAiModelsPayload()
    base_url = body.baseUrl.strip() or settings.openai_base_url
    api_key = body.apiKey.strip() or settings.openai_api_key
    listing = await asr_llm.list_openai_models(
        settings,
        force=True,
        base_url=base_url,
        api_key=api_key,
    )
    return {
        "base": normalize_openai_base_url(base_url),
        "models": listing.get("models") or [],
        "live": bool(listing.get("live")),
        "error": listing.get("error") or "",
        "selected": {
            "asr": settings.openai_asr_model,
            "chat": settings.openai_chat_model,
        },
    }


@router.get("/openai/models", description="读取已保存 OpenAI 兼容配置的 /v1/models 列表。")
async def saved_openai_models(request: Request, refresh: bool = False):
    settings = _settings(request)
    listing = await asr_llm.list_openai_models(settings, force=refresh)
    return {
        "base": normalize_openai_base_url(settings.openai_base_url),
        "models": listing.get("models") or [],
        "live": bool(listing.get("live")),
        "error": listing.get("error") or "",
        "selected": {
            "asr": settings.openai_asr_model,
            "chat": settings.openai_chat_model,
        },
    }


@router.get("/jobs/{job_id}")
async def get_job(request: Request, job_id: str):
    job = _store(request).get_job(job_id)
    if not job or job.get("kind") != "asr":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})
    return _trim(job, full=True)


@router.post("/jobs")
async def create_job(request: Request, payload: AsrJobPayload):
    settings = _settings(request)
    if settings.asr_provider == "none":
        raise HTTPException(status_code=400, detail={"code": "asr_disabled", "message": "ASR 未启用"})
    source = (payload.source or "bilibili").strip().lower()
    if source not in ("bilibili", "url"):
        raise HTTPException(status_code=400, detail={"code": "bad_source", "message": "source 只能是 bilibili 或 url"})
    if source == "url":
        if not payload.url or not is_allowed(payload.url):
            raise HTTPException(status_code=400, detail={"code": "bad_url", "message": "不支持的音频地址"})
        try:
            await validate_remote_url(payload.url, allowed_hosts=ALLOWED_MEDIA_HOSTS)
        except UnsafeUrl as exc:
            raise HTTPException(status_code=400, detail={"code": "bad_url", "message": str(exc)}) from exc
    elif not payload.bvid or not payload.cid:
        raise HTTPException(status_code=400, detail={"code": "missing_args", "message": "缺少 bvid / cid"})
    job = request.app.state.asr.start(payload.model_dump())
    return _trim(job)


class AsrBatchPayload(BaseModel):
    kind: str = "season"
    id: int = 0
    mid: int = 0
    limit: int = Field(10, ge=1, le=50)
    language: str = "auto"
    model: str = ""
    translateTo: str = ""
    translateModel: str = ""
    summary: bool = False
    title: str = ""


BATCH_MAX_PAGES = 20


async def _playlist_page(client: Any, kind: str, mid: int, playlist_id: int, page: int) -> dict[str, Any]:
    if kind == "season":
        return await playlist_service.get_season(client, mid, playlist_id, page)
    if kind == "series":
        return await playlist_service.get_series(client, mid, playlist_id, page)
    return await playlist_service.get_fav(client, playlist_id, page)


async def _collect_videos(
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
            if not item.get("bvid"):
                continue
            collected.append(item)
            if len(collected) >= limit:
                break
        if not data.get("hasMore"):
            break
        page += 1
    if not total:
        total = len(collected)
    return collected[:limit], total


async def _resolve_cid(client: Any, bvid: str, page: int) -> int:
    pages = await video_service.get_pages(client, bvid)
    if not pages:
        return 0
    chosen = next((p for p in pages if int(p.get("page") or 0) == int(page)), pages[0])
    return int(chosen.get("cid") or 0)


@router.post(
    "/batch",
    description="为合集/系列/收藏夹批量创建语音转写任务：逐集按分P解析 cid 后各建一个 ASR 任务，任务字段与单视频 POST /api/asr/jobs 一致。 limit 上限 50，超出返回 422。",
)
async def create_batch(request: Request, payload: AsrBatchPayload):
    settings = _settings(request)
    if settings.asr_provider == "none":
        raise HTTPException(status_code=400, detail={"code": "asr_disabled", "message": "ASR 未启用"})
    kind = (payload.kind or "").strip().lower()
    if kind not in ("season", "series", "fav"):
        raise HTTPException(status_code=400, detail={"code": "bad_kind", "message": "kind 只能是 season/series/fav"})
    if not payload.id:
        raise HTTPException(status_code=400, detail={"code": "missing_id", "message": "缺少播放列表 ID"})
    if kind in ("season", "series") and not payload.mid:
        raise HTTPException(status_code=400, detail={"code": "missing_mid", "message": "缺少 UP 主 ID"})
    client = request.app.state.bili
    videos, total = await _collect_videos(client, kind, payload.mid, payload.id, payload.limit)
    items: list[dict[str, Any]] = []
    for video in videos:
        bvid = video.get("bvid") or ""
        page = int(video.get("page") or 1)
        cid = int(video.get("cid") or 0)
        if not cid:
            cid = await _resolve_cid(client, bvid, page)
        title = video.get("title") or payload.title or bvid
        job = request.app.state.asr.start(
            {
                "bvid": bvid,
                "cid": cid,
                "aid": int(video.get("aid") or 0),
                "title": title,
                "page": page,
                "duration": int(video.get("duration") or 0),
                "bangumi": bool(video.get("bangumi")),
                "language": payload.language or "auto",
                "model": payload.model or "",
                "translateTo": payload.translateTo or "",
                "translateModel": payload.translateModel or "",
                "summary": bool(payload.summary),
                "skipSponsor": False,
                "skipSilence": False,
            }
        )
        items.append(
            {
                "bvid": bvid,
                "cid": cid,
                "title": title,
                "page": page,
                "jobId": job.get("id") or "",
                "status": job.get("status") or "queued",
            }
        )
    overall = max(total, len(items))
    return {
        "count": len(items),
        "total": overall,
        "truncated": overall > len(items),
        "items": items,
    }


@router.post("/upload")
async def upload_audio(
    request: Request,
    file: UploadFile = File(...),
    title: str = Form(""),
    language: str = Form("auto"),
    model: str = Form(""),
    translateTo: str = Form(""),
    translateModel: str = Form(""),
    summary: bool = Form(False),
    skipSponsor: bool = Form(False),
    skipSilence: bool = Form(False),
):
    settings = _settings(request)
    if settings.asr_provider == "none":
        raise HTTPException(status_code=400, detail={"code": "asr_disabled", "message": "ASR 未启用"})
    suffix = Path(file.filename or "audio").suffix.lower() or ".bin"
    if suffix not in ALLOWED_UPLOAD_SUFFIXES:
        raise HTTPException(status_code=400, detail={"code": "bad_format", "message": "不支持的音视频格式"})
    dest = Path(settings.tmp_dir) / f"upload-{uuid.uuid4().hex[:10]}{suffix}"
    max_bytes = settings.asr_max_upload_mb * 1024 * 1024
    size = 0
    try:
        with dest.open("wb") as fh:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail={"code": "too_large", "message": f"文件超过 {settings.asr_max_upload_mb}MB"},
                    )
                fh.write(chunk)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    finally:
        await file.close()
    if size < 1024:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail={"code": "empty_file", "message": "文件为空"})
    job = request.app.state.asr.start(
        {
            "source": "upload",
            "audioPath": str(dest),
            "title": title or file.filename or "上传音频",
            "language": language,
            "model": model,
            "translateTo": translateTo,
            "translateModel": translateModel,
            "summary": summary,
            "skipSponsor": skipSponsor,
            "skipSilence": skipSilence,
            "duration": 0,
        }
    )
    return _trim(job)


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(request: Request, job_id: str):
    job = _store(request).get_job(job_id)
    if not job or job.get("kind") != "asr":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})
    ok = request.app.state.jobs.cancel(job_id)
    return {"ok": ok}


@router.delete("/jobs/{job_id}")
async def delete_job(request: Request, job_id: str):
    store = _store(request)
    job = store.get_job(job_id)
    if not job or job.get("kind") != "asr":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})
    request.app.state.jobs.cancel(job_id)
    settings = _settings(request)
    base = Path(settings.subtitle_dir)
    for suffix in (
        ".srt",
        ".vtt",
        ".ass",
        ".txt",
        ".json",
        ".translated.srt",
        ".translated.vtt",
        ".translated.ass",
        ".translated.txt",
        ".translated.json",
    ):
        (base / f"{job_id}{suffix}").unlink(missing_ok=True)
    audio_path = Path(str((job.get("payload") or {}).get("audioPath") or ""))
    try:
        tmp_dir = Path(settings.tmp_dir).resolve()
        resolved_audio = audio_path.resolve()
        if resolved_audio.is_relative_to(tmp_dir):
            resolved_audio.unlink(missing_ok=True)
    except OSError, ValueError:
        pass
    (Path(settings.download_dir) / f"srcaudio-{job_id}.mp3").unlink(missing_ok=True)
    store.delete_job(job_id)
    return {"ok": True}


@router.get("/jobs/{job_id}/events")
async def job_events(request: Request, job_id: str):
    store = _store(request)
    job = store.get_job(job_id)
    if not job or job.get("kind") != "asr":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})

    async def stream():
        last: str = ""
        while True:
            job = store.get_job(job_id)
            if not job:
                yield 'event: error\ndata: {"message":"任务不存在"}\n\n'
                return
            snapshot = {
                "id": job_id,
                "status": job["status"],
                "stage": job.get("stage"),
                "message": job.get("message"),
                "progress": job.get("progress"),
                "updatedAt": job.get("updated_at"),
            }
            text = json.dumps(snapshot, ensure_ascii=False)
            if text != last:
                last = text
                yield f"event: progress\ndata: {text}\n\n"
            if job["status"] in ("done", "error", "cancelled"):
                yield "event: done\ndata: {}\n\n"
                return
            await asyncio.sleep(0.7)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"cache-control": "no-cache", "x-accel-buffering": "no", "connection": "keep-alive"},
    )


@router.get("/jobs/{job_id}/subtitle")
async def download_subtitle(
    request: Request,
    job_id: str,
    format: str = Query("srt"),
    translated: int = 0,
):
    if format not in FORMAT_MEDIA:
        raise HTTPException(status_code=400, detail={"code": "bad_format", "message": "不支持的字幕格式"})
    store = _store(request)
    job = store.get_job(job_id)
    if not job or job.get("kind") != "asr":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})
    settings = _settings(request)
    suffix = f"{'.translated' if translated else ''}.{format}"
    path = Path(settings.subtitle_dir) / f"{job_id}{suffix}"
    if not path.exists():
        raise HTTPException(status_code=404, detail={"code": "not_ready", "message": "字幕尚未生成"})
    media_type, ext = FORMAT_MEDIA[format]
    title = ((job.get("payload") or {}).get("title") or job_id)[:60]
    safe = "".join(ch for ch in title if ch not in '\\/:*?"<>|').strip() or job_id
    return FileResponse(path, media_type=media_type, filename=f"{safe}{'-译' if translated else ''}.{ext}")


@router.get("/jobs/{job_id}/audio")
async def download_audio(request: Request, job_id: str):
    job = _store(request).get_job(job_id)
    if not job or job.get("kind") != "asr":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})
    if job.get("status") != "done":
        raise HTTPException(status_code=409, detail={"code": "not_ready", "message": "音频尚未生成"})
    settings = _settings(request)
    path = Path(settings.download_dir) / f"srcaudio-{job_id}.mp3"
    if not path.exists():
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "音频文件未保留"})
    return FileResponse(path, media_type="audio/mpeg", filename=f"{job_id}.mp3")


class LocalModelPayload(BaseModel):
    model: str = ""


def _local_models_module():

    try:
        from ..asr import models as asr_models
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "models_unavailable", "message": f"本地模型模块不可用：{exc}"},
        ) from exc
    return asr_models


_LANG_LABELS = {"zh": "中文", "en": "英语", "ja": "日语", "ko": "韩语", "yue": "粤语"}


def _lang_text(langs: Any) -> str:
    if isinstance(langs, (list, tuple)):
        return " / ".join(_LANG_LABELS.get(str(code), str(code)) for code in langs)
    return str(langs or "")


def _local_model_status(module, model_id: str, data_dir: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    installed = False
    try:
        installed = bool(module.is_model_ready(model_id, data_dir))
    except Exception:
        installed = False
    return {"installed": installed, "path": f"data/models/asr/{model_id}" if installed else ""}


@router.get("/local-models", description="本地模型清单：是否已下载、体积、下载目录，以及 GitHub 加速镜像的生效方式。")
async def local_models(request: Request):

    module = _local_models_module()
    settings = _settings(request)
    items = []
    for item in module.CATALOG:
        model_id = getattr(item, "id", "") or item.get("id", "")
        entry = {
            "id": model_id,
            "label": getattr(item, "label", "") or item.get("label", ""),
            "langs": getattr(item, "langs", "") or item.get("langs", ""),
            "langLabels": _lang_text(getattr(item, "langs", "") or item.get("langs", "")),
            "sizeMb": getattr(item, "size_mb", 0) or item.get("size_mb", 0),
            "note": getattr(item, "note", "") or item.get("note", ""),
            "url": getattr(item, "url", "") or item.get("url", ""),
        }
        entry.update(_local_model_status(module, model_id, settings.data_dir))
        items.append(entry)
    return {
        "items": items,
        "dir": "data/models/asr",
        "ghProxy": os.environ.get("BILIDOCK_GH_PROXY", "") or "auto",
    }


@router.get("/local-models/jobs/{job_id}")
async def local_model_job(request: Request, job_id: str):
    job = _store(request).get_job(job_id)
    if not job or job.get("kind") != "asr-model":
        raise HTTPException(status_code=404, detail={"code": "job_not_found", "message": "任务不存在"})
    return _trim(job)


@router.post("/local-models/download", description="下载并解压一个本地模型；返回任务 id，前端按进度轮询。")
async def download_local_model(request: Request, payload: LocalModelPayload):

    module = _local_models_module()
    settings = _settings(request)
    model_id = (payload.model or "").strip()
    known = {(getattr(item, "id", "") or item.get("id", "")) for item in module.CATALOG}
    if model_id not in known:
        raise HTTPException(
            status_code=400,
            detail={"code": "unknown_model", "message": f"未知的本地模型：{model_id or '(空)'}"},
        )

    def run(ctx, data):
        def report(frac: float, stage: str) -> None:
            ctx.check()
            ctx.store.update_job(ctx.job_id, progress=max(0.0, min(0.99, float(frac))), stage=stage)

        try:
            module.ensure_model(data["model"], progress=report, data_dir=settings.data_dir)
        except Exception as exc:
            raise RuntimeError(f"{type(exc).__name__}: {exc}") from exc
        return {"model": data["model"], "path": "data/models/asr/" + data["model"]}

    job = request.app.state.jobs.submit("asr-model", {"model": model_id}, run)
    return job
