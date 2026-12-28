from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse

from ..cast import CastError, CastSegmentError, CastService, parse_key, rewrite_playlist, signed_key
from ..config import Settings

router = APIRouter(prefix="/api", tags=["cast"])

MEDIA_TYPES = {".m3u8": "application/vnd.apple.mpegurl", ".ts": "video/mp2t", ".m4s": "video/iso.segment"}


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _service(request: Request) -> CastService:
    return request.app.state.cast


def _forbidden(message: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"code": "cast_denied", "message": message})


@router.get(
    "/video/{bvid}/cast/options", description="投屏可用的清晰度（含游客可用的 1080P），返回带签名的 m3u8 地址。"
)
async def cast_options(
    request: Request, bvid: str, cid: int = Query(..., ge=1), ep_id: int = Query(0, ge=0), bangumi: bool = False
):

    service = _service(request)
    settings = _settings(request)
    try:
        data = await service.options(bvid, cid, ep_id=ep_id, bangumi=bangumi)
    except CastError as exc:
        raise HTTPException(status_code=400, detail={"code": "cast_unavailable", "message": str(exc)}) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail={"code": "cast_upstream", "message": f"获取投屏清晰度失败：{exc}"}
        ) from exc
    for item in data["qualities"]:
        if item.get("mode") == "direct":
            item["desc"] = "会员预览直链 · 当前账号可用片段"
            continue
        item["url"] = service.playlist_url(bvid, cid, int(item["qn"]))
        item["mode"] = "remux"
        item["desc"] = "服务端直封 HLS · 不转码"
    data["bvid"] = bvid
    data["cid"] = cid
    data["secret"] = bool(settings.secret_key)
    return data


@router.get("/cast/{key}/index.m3u8")
async def cast_playlist(request: Request, key: str, sig: str = ""):
    service = _service(request)
    settings = _settings(request)
    try:
        bvid, cid, qn = parse_key(key)
    except CastError as exc:
        raise HTTPException(status_code=404, detail={"code": "cast_not_found", "message": str(exc)}) from exc
    if sig != signed_key(settings.secret_key, bvid, cid, qn):
        raise _forbidden("投屏链接已失效，请回到 App 重新点击投屏")
    session = service.get(key)
    if session is not None and not (session["dir"] / "index.m3u8").exists():
        session = None
    if not session:
        try:
            session = await service.ensure(bvid, cid, qn)
        except CastError as exc:
            raise HTTPException(status_code=503, detail={"code": "cast_failed", "message": str(exc)}) from exc
    try:
        playlist = await service.wait_playlist(key)
    except CastError as exc:
        raise HTTPException(status_code=503, detail={"code": "cast_failed", "message": str(exc)}) from exc
    body = rewrite_playlist(playlist.read_text(encoding="utf-8"), sig)
    return PlainTextResponse(body, media_type="application/vnd.apple.mpegurl")


@router.get("/cast/{key}/{name}")
async def cast_segment(request: Request, key: str, name: str, sig: str = ""):
    service = _service(request)
    settings = _settings(request)
    try:
        bvid, cid, qn = parse_key(key)
    except CastError as exc:
        raise HTTPException(status_code=404, detail={"code": "cast_not_found", "message": str(exc)}) from exc
    if sig != signed_key(settings.secret_key, bvid, cid, qn):
        raise _forbidden("投屏链接已失效，请回到 App 重新点击投屏")

    safe = Path(name).name
    suffix = Path(safe).suffix.lower()
    if suffix not in MEDIA_TYPES or safe != name:
        raise HTTPException(status_code=400, detail={"code": "cast_bad_segment", "message": "非法分片"})
    session = service.get(key)
    if not session:
        raise HTTPException(status_code=404, detail={"code": "cast_expired", "message": "投屏会话已结束"})
    try:
        path = await service.wait_segment(key, safe)
    except CastSegmentError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": str(exc)},
            headers={"Retry-After": "1"},
        ) from exc
    except CastError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "cast_segment_failed", "message": str(exc)},
            headers={"Retry-After": "1"},
        ) from exc
    return FileResponse(path, media_type=MEDIA_TYPES[suffix], filename=safe)
