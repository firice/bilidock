from __future__ import annotations

import json
import xml.sax.saxutils as saxutils
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from .. import linkhandler, media_rules
from ..bili import bangumi as bangumi_service
from ..bili import comments as comments_service
from ..bili import danmaku as danmaku_service
from ..bili import feed as feed_service
from ..bili import live as live_service
from ..bili import playlist as playlist_service
from ..bili import search as search_service
from ..bili import sizes as size_probe
from ..bili import user as user_service
from ..bili import video as video_service
from ..bili.client import BiliClient
from ..bili.errors import BiliError
from ..config import Settings
from ..store import Store

router = APIRouter(prefix="/api", tags=["bilibili"])


def _bili(request: Request) -> BiliClient:
    return request.app.state.bili


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _store(request: Request) -> Store:
    return request.app.state.store


@router.get("/feed/recommend")
async def feed_recommend(request: Request, page: int = Query(1, ge=1, le=50)):
    return await feed_service.recommend(_bili(request), page)


@router.get("/feed/popular")
async def feed_popular(request: Request, page: int = Query(1, ge=1, le=50)):
    return await feed_service.popular(_bili(request), page)


@router.get("/feed/ranking")
async def feed_ranking(request: Request, rid: int = Query(0, ge=0, le=9999)):
    return await feed_service.ranking(_bili(request), rid)


@router.get("/feed/live")
async def feed_live(request: Request):
    return await feed_service.live_recommend(_bili(request))


@router.get("/search")
async def search(
    request: Request,
    q: str = Query(..., min_length=1),
    type: str = "video",
    page: int = Query(1, ge=1, le=50),
    order: str = "",
    duration: str = "",
):
    q = q.strip()
    if not q:
        raise HTTPException(status_code=422, detail={"code": "empty_query", "message": "搜索关键词不能为空"})
    return await search_service.search(_bili(request), q, kind=type, page=page, order=order, duration=duration)


@router.get("/search/suggest")
async def suggest(request: Request, q: str = ""):
    return {"items": await search_service.suggest(_bili(request), q)}


@router.get("/search/options")
async def search_options():
    return {
        "types": [
            {"value": "video", "label": "视频"},
            {"value": "user", "label": "UP 主 / 频道"},
            {"value": "live", "label": "直播间"},
            {"value": "bangumi", "label": "番剧"},
            {"value": "movie", "label": "影视"},
            {"value": "article", "label": "专栏"},
            {"value": "topic", "label": "话题"},
        ],
        "orders": search_service.SORT_OPTIONS,
        "durations": search_service.DURATION_OPTIONS,
        "ranking": feed_service.RANKING_CATEGORIES,
    }


@router.get("/video/{bvid}")
async def video_detail(request: Request, bvid: str, p: int = Query(1, ge=1)):
    bvid = video_service.parse_bvid(bvid)
    detail = await video_service.get_detail(_bili(request), _settings(request), bvid, p)
    detail["isFavorite"] = _store(request).is_favorite(detail["bvid"])
    return detail


@router.get("/video/{bvid}/playurl")
async def video_playurl(
    request: Request,
    bvid: str,
    cid: int = Query(..., ge=1),
    qn: int | None = None,
    bangumi: bool = False,
    ep_id: int = Query(0, ge=0),
):
    bvid = video_service.parse_bvid(bvid)
    return await video_service.get_playurl(
        _bili(request), _settings(request), bvid, cid, qn=qn, bangumi=bangumi, ep_id=ep_id
    )


def _pick_video(play: dict[str, Any], qn: int | None) -> dict[str, Any] | None:
    videos = play.get("qualities") or []
    if not videos:
        return None
    if qn:
        exact = next((v for v in videos if int(v["id"]) == int(qn)), None)
        if exact:
            return exact
        lower = [v for v in videos if int(v["id"]) <= int(qn)]
        if lower:
            return lower[0]
    return videos[0]


def _pick_audio(play: dict[str, Any], audio_qn: int | None) -> dict[str, Any] | None:
    audios = play.get("audios") or []
    if not audios:
        return None
    if audio_qn:
        exact = next((a for a in audios if int(a["id"]) == int(audio_qn)), None)
        if exact:
            return exact
    return max(audios, key=lambda a: int(a.get("bandwidth") or 0))


def _stream_candidates(stream: dict[str, Any] | None) -> list[str]:
    """Return the signed primary URL followed by same-track backups.

    video.py keeps both proxied and raw backup fields for callers that need
    different transport details.  MPD/stream routes must prefer the proxied
    values, while still accepting the raw shape used by lightweight test
    stubs and older cached responses.
    """
    if not stream:
        return []
    values: list[Any] = [stream.get("url") or stream.get("rawUrl") or ""]
    backups = stream.get("backupUrls")
    if not backups:
        backups = stream.get("rawBackupUrls")
    if isinstance(backups, (list, tuple)):
        values.extend(backups)
    return [str(value).strip() for value in values if str(value or "").strip()]


def _stream_candidate(stream: dict[str, Any] | None, index: int = 0) -> str:
    candidates = _stream_candidates(stream)
    if index < 0 or index >= len(candidates):
        return ""
    return candidates[index]


async def _resolve_cid(request: Request, bvid: str, cid: int | None, page: int = 1) -> int:
    if cid:
        return cid
    pages = await video_service.get_pages(_bili(request), bvid)
    if not pages:
        raise HTTPException(status_code=404, detail={"code": "no_pages", "message": "视频没有可用分P"})
    chosen = next((p for p in pages if int(p.get("page") or 0) == int(page)), pages[0])
    return int(chosen.get("cid") or 0)


def _absolute(request: Request, path: str) -> str:
    if path.startswith(("http://", "https://")):
        return path
    return str(request.base_url).rstrip("/") + path


async def _progressive_of(
    request: Request,
    bvid: str,
    cid: int,
    qn: int | None,
    play: dict[str, Any],
) -> dict[str, Any] | None:

    durl = play.get("durl") or []
    if durl:
        item = durl[0] or {}
        quality = int(item.get("quality") or 0)
        return {
            "url": item.get("url") or "",
            "quality": quality,
            "desc": video_service.quality_desc(quality, play.get("acceptQuality"), play.get("acceptDescription"))
            or f"{quality}P",
            "format": play.get("format") or "",
            "size": int(item.get("size") or 0),
            "sizeExact": bool(item.get("size")),
            "rawUrl": item.get("rawUrl") or "",
            "source": play.get("source") or "",
        }
    try:
        stream = await video_service.get_progressive(_bili(request), _settings(request), bvid, cid, qn=qn)
    except BiliError:
        return None
    return {
        "url": stream.get("url") or "",
        "quality": int(stream.get("quality") or 0),
        "desc": stream.get("desc") or f"{int(stream.get('quality') or 0)}P",
        "format": stream.get("format") or "",
        "size": int(stream.get("size") or 0),
        "sizeExact": bool(stream.get("size")),
        "rawUrl": stream.get("rawUrl") or "",
        "source": stream.get("source") or "html5",
    }


@router.get(
    "/video/{bvid}/progressive",
    description="Single progressive mp4 (video+audio) for casting and ffmpeg-free playback.",
)
async def video_progressive(
    request: Request,
    bvid: str,
    cid: int = Query(..., ge=1),
    qn: int | None = None,
    ep_id: int = Query(0, ge=0),
):

    bvid = video_service.parse_bvid(bvid)
    try:
        stream = await video_service.get_progressive(_bili(request), _settings(request), bvid, cid, qn=qn, ep_id=ep_id)
    except BiliError as exc:
        status = 409 if exc.code == -10403 else exc.status
        raise HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message}) from exc
    return {
        "bvid": bvid,
        "cid": cid,
        "url": stream.get("url") or "",
        "quality": int(stream.get("quality") or 0),
        "desc": stream.get("desc") or "",
        "format": stream.get("format") or "",
        "size": int(stream.get("size") or 0),
        "source": stream.get("source") or "html5",
        "expiresHint": stream.get("expiresHint") or "",
        "isPreview": bool(stream.get("isPreview")),
    }


@router.get(
    "/video/{bvid}/formats",
    description="List every selectable video/audio representation for downloads and players. `sizes=true`（默认）会对每条流做一次 Range 探测，拿到 CDN 上的精确字节数； 前端关掉它可以省掉这几次请求，只剩带宽估算值。",
)
async def video_formats(
    request: Request,
    bvid: str,
    cid: int | None = Query(None, ge=1),
    qn: int | None = None,
    audio: int | None = None,
    bangumi: bool = False,
    ep_id: int = Query(0, ge=0),
    page: int = Query(1, ge=1),
    sizes_probe: bool = Query(True, alias="sizes"),
):

    bvid = video_service.parse_bvid(bvid)
    cid = await _resolve_cid(request, bvid, cid, page)
    play = await video_service.get_playurl(
        _bili(request), _settings(request), bvid, cid, qn=qn, bangumi=bangumi, ep_id=ep_id
    )
    duration = int(play.get("duration") or 0)

    def enrich(stream: dict[str, Any], kind: str) -> dict[str, Any]:
        bandwidth = int(stream.get("bandwidth") or 0)
        return {
            **stream,
            "kind": kind,
            "sizeBytes": int(bandwidth * duration / 8) if bandwidth and duration else 0,
        }

    videos = [enrich(v, "video") for v in play.get("qualities") or []]
    audios = [enrich(a, "audio") for a in play.get("audios") or []]
    chosen_video = _pick_video(play, qn)
    chosen_audio = _pick_audio(play, audio)
    progressive = await _progressive_of(request, bvid, cid, qn, play)
    if sizes_probe:
        targets = [v.get("rawUrl") or "" for v in videos]
        targets += [a.get("rawUrl") or "" for a in audios]
        if progressive:
            targets.append(progressive.get("rawUrl") or "")
        exact = await size_probe.probe([u for u in targets if u])
        size_probe.attach(videos, exact)
        size_probe.attach(audios, exact)
        if progressive:
            size = exact.get(size_probe._cache_key(progressive.get("rawUrl") or ""))
            if size:
                progressive["size"] = size
                progressive["sizeExact"] = True
    return {
        "bvid": bvid,
        "cid": cid,
        "duration": duration,
        "dash": bool(play.get("dash")),
        "videos": videos,
        "audios": audios,
        "durl": play.get("durl") or [],
        "acceptQuality": play.get("acceptQuality") or [],
        "isPreview": bool(play.get("isPreview")),
        "isLogin": bool(play.get("isLogin")),
        "bangumi": bool(play.get("bangumi")),
        "source": play.get("source") or "",
        "progressive": progressive,
        "recommended": {
            "video": chosen_video["id"] if chosen_video else 0,
            "audio": chosen_audio["id"] if chosen_audio else 0,
        },
    }


@router.get(
    "/video/{bvid}/stream",
    description="Redirect to a signed CDN stream. audio -> best (or audioQn) audio-only stream video-only -> best (or qn) video-only DASH stream video -> muxed stream when the video only offers durl",
)
async def video_stream(
    request: Request,
    bvid: str,
    cid: int | None = Query(None, ge=1),
    type: str = Query("audio", pattern="^(audio|video|video-only)$"),
    qn: int | None = None,
    audioQn: int | None = None,
    video_index: int = Query(0, ge=0, le=2),
    audio_index: int = Query(0, ge=0, le=2),
    bangumi: bool = False,
    page: int = Query(1, ge=1),
    ep_id: int = Query(0, ge=0),
):

    bvid = video_service.parse_bvid(bvid)
    cid = await _resolve_cid(request, bvid, cid, page)
    play = await video_service.get_playurl(
        _bili(request), _settings(request), bvid, cid, qn=qn, bangumi=bangumi, ep_id=ep_id
    )
    target = ""
    kind = type
    if type == "audio":
        stream = _pick_audio(play, audioQn)
        if stream:
            target = _stream_candidate(stream, audio_index)
            kind = f"audio-{stream.get('id')}"
    elif type == "video-only":
        stream = _pick_video(play, qn)
        if stream:
            target = _stream_candidate(stream, video_index)
            kind = f"video-{stream.get('id')}"
    else:
        durl = play.get("durl") or []
        direct = next((item for item in durl if _stream_candidates(item)), None)
        if direct:
            target = _stream_candidate(direct, video_index)
            kind = "video-muxed"
    if not target:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "needs_merge",
                "message": "该视频为 DASH 流，合并音视频请创建下载任务：POST /api/download/jobs",
            },
        )
    return RedirectResponse(
        _absolute(request, target),
        status_code=302,
        headers={"x-bilidock-stream": kind, "cache-control": "no-store"},
    )


@router.get("/video/{bvid}/audio", description="Best audio stream metadata, convenient for ASR agents.")
async def video_audio(
    request: Request,
    bvid: str,
    cid: int | None = Query(None, ge=1),
    audioQn: int | None = None,
    bangumi: bool = False,
    page: int = Query(1, ge=1),
    ep_id: int = Query(0, ge=0),
):

    bvid = video_service.parse_bvid(bvid)
    cid = await _resolve_cid(request, bvid, cid, page)
    play = await video_service.get_playurl(_bili(request), _settings(request), bvid, cid, bangumi=bangumi, ep_id=ep_id)
    stream = _pick_audio(play, audioQn)
    if not stream:
        raise HTTPException(status_code=404, detail={"code": "no_audio", "message": "没有可用的音频流"})
    return {
        "bvid": bvid,
        "cid": cid,
        "duration": play.get("duration") or 0,
        "id": stream.get("id"),
        "label": stream.get("label"),
        "bandwidth": stream.get("bandwidth"),
        "url": stream.get("url"),
        "rawUrl": stream.get("rawUrl"),
        "audios": [
            {"id": a.get("id"), "label": a.get("label"), "bandwidth": a.get("bandwidth"), "url": a.get("url")}
            for a in play.get("audios") or []
        ],
    }


@router.get("/video/{bvid}/danmaku/export")
async def video_danmaku_export(
    request: Request,
    bvid: str,
    cid: int = Query(..., ge=1),
    format: str = Query("json", pattern="^(json|srt|ass)$"),
):
    items = await danmaku_service.get_danmaku(_bili(request), cid)
    if format == "json":
        return {"items": items, "count": len(items)}
    from ..asr import formats as asr_formats

    segments = [asr_formats.Segment(start=item["t"], end=item["t"] + 4.0, text=item["text"]) for item in items]
    stem = f"{bvid}.{cid}.danmaku"
    if format == "srt":
        return Response(
            asr_formats.to_srt(segments),
            media_type="application/x-subrip; charset=utf-8",
            headers={"content-disposition": f'attachment; filename="{stem}.srt"'},
        )
    return Response(
        asr_formats.to_ass(segments),
        media_type="text/x-ssa; charset=utf-8",
        headers={"content-disposition": f'attachment; filename="{stem}.ass"'},
    )


@router.get("/video/{bvid}/related")
async def video_related(request: Request, bvid: str):
    bvid = video_service.parse_bvid(bvid)
    return {"items": await video_service.get_related(_bili(request), bvid)}


@router.get("/video/{bvid}/danmaku")
async def video_danmaku(request: Request, bvid: str, cid: int = Query(..., ge=1)):
    items = await danmaku_service.get_danmaku(_bili(request), cid)
    return {"items": items, "count": len(items)}


@router.get("/video/{bvid}/videoshot")
async def video_shot(request: Request, bvid: str):
    bvid = video_service.parse_bvid(bvid)
    return await video_service.get_videoshot(_bili(request), bvid)


@router.get("/video/{bvid}/sponsor")
async def video_sponsor(request: Request, bvid: str):
    bvid = video_service.parse_bvid(bvid)
    prefs = _store(request).get("prefs") or {}
    return {
        "segments": await video_service.get_sponsor_segments(
            _bili(request),
            bvid,
            servers=prefs.get("sponsorServers"),
            categories=prefs.get("sponsorCategories"),
        )
    }


@router.get("/video/{bvid}/silence", description="检测无声片段，播放器据此跳过静音（结果按 cid 缓存）。")
async def video_silence(
    request: Request,
    bvid: str,
    cid: int = Query(..., ge=1),
    noiseDb: float = Query(-32.0, ge=-80.0, le=-5.0),
    minSeconds: float = Query(0.8, ge=0.2, le=10.0),
):

    bvid = video_service.parse_bvid(bvid)
    settings = _settings(request)
    cache = Path(settings.cache_dir) / "silence" / f"{bvid}-{cid}-{noiseDb:g}-{minSeconds:g}.json"
    if cache.exists():
        try:
            payload = json.loads(cache.read_text(encoding="utf-8"))
            if payload.get("segments") is not None:
                return {**payload, "cached": True}
        except ValueError, OSError:
            pass
    try:
        payload = await media_rules.analyse_silence(
            _bili(request), settings, bvid, cid, noise_db=noiseDb, min_seconds=minSeconds
        )
    except BiliError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message}) from exc
    except media_rules.RuleError as exc:
        raise HTTPException(status_code=422, detail={"code": "silence", "message": str(exc)}) from exc
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return {**payload, "cached": False}


@router.get("/video/{bvid}/comments")
async def video_comments(
    request: Request,
    bvid: str,
    sort: str = "hot",
    offset: str = "",
    aid: int | None = None,
    ps: int = Query(20, ge=10, le=30),
):
    if aid is None:
        data = await video_service.get_view(_bili(request), video_service.parse_bvid(bvid))
        aid = int(data.get("aid") or 0)
    return await comments_service.get_comments(_bili(request), aid, sort=sort, offset=offset, ps=ps)


@router.get(
    "/comments/{aid}/replies",
    description="楼中楼回复；pages>1 时一次顺带抓多页（去重后一起返回），给「展开 N 条回复」补全用。",
)
async def comment_replies(
    request: Request,
    aid: int,
    root: int,
    pn: int = Query(1, ge=1, le=200),
    ps: int = Query(20, ge=10, le=30),
    pages: int = Query(1, ge=1, le=5),
):

    return await comments_service.get_replies(_bili(request), aid, root, pn, ps=ps, pages=pages)


@router.get("/video/{bvid}/subtitles")
async def video_subtitles(request: Request, bvid: str, cid: int, aid: int):
    bvid = video_service.parse_bvid(bvid)
    return {
        "items": await video_service.get_subtitles(_bili(request), _settings(request), _store(request), bvid, cid, aid)
    }


@router.get("/video/{bvid}/subtitle/{lang}.srt")
async def video_subtitle_file(request: Request, bvid: str, lang: str, cid: int, aid: int):
    bvid = video_service.parse_bvid(bvid)
    items = await video_service.get_subtitles(_bili(request), _settings(request), _store(request), bvid, cid, aid)
    if not any(item["lan"] == lang for item in items):
        raise HTTPException(status_code=404, detail={"code": "subtitle", "message": "字幕不存在或需要登录"})
    path = Path(_settings(request).subtitle_dir) / video_service.subtitle_filename(bvid, lang)
    if not path.exists():
        raise HTTPException(status_code=404, detail={"code": "subtitle", "message": "字幕文件不存在"})
    return FileResponse(path, media_type="text/plain; charset=utf-8", filename=f"{bvid}.{lang}.srt")


@router.get(
    "/video/{bvid}/subtitle/{lang}.{fmt}", description="Download a Bilibili subtitle converted to srt/vtt/ass/txt/json."
)
async def video_subtitle_export(
    request: Request,
    bvid: str,
    lang: str,
    fmt: str,
    cid: int,
    aid: int,
):

    if fmt not in ("srt", "vtt", "ass", "txt", "json"):
        raise HTTPException(status_code=400, detail={"code": "bad_format", "message": "format 不支持"})
    bvid = video_service.parse_bvid(bvid)
    items = await video_service.get_subtitles(_bili(request), _settings(request), _store(request), bvid, cid, aid)
    if not any(item["lan"] == lang for item in items):
        raise HTTPException(status_code=404, detail={"code": "subtitle", "message": "字幕不存在或需要登录"})
    path = Path(_settings(request).subtitle_dir) / video_service.subtitle_filename(bvid, lang)
    if not path.exists():
        raise HTTPException(status_code=404, detail={"code": "subtitle", "message": "字幕文件不存在"})
    from ..asr import formats as asr_formats

    segments = asr_formats.parse_srt(path.read_text(encoding="utf-8"))
    media = {
        "srt": "application/x-subrip; charset=utf-8",
        "vtt": "text/vtt; charset=utf-8",
        "ass": "text/x-ssa; charset=utf-8",
        "txt": "text/plain; charset=utf-8",
        "json": "application/json; charset=utf-8",
    }[fmt]
    body = {
        "srt": asr_formats.to_srt,
        "vtt": asr_formats.to_vtt,
        "ass": asr_formats.to_ass,
        "txt": asr_formats.to_txt,
        "json": lambda segs: asr_formats.to_json(segs, {"bvid": bvid, "lang": lang}),
    }[fmt](segments)
    return Response(
        body,
        media_type=media,
        headers={"content-disposition": f'attachment; filename="{bvid}.{lang}.{fmt}"'},
    )


@router.get("/video/{bvid}/mpd")
async def video_mpd(
    request: Request,
    bvid: str,
    cid: int = Query(..., ge=1),
    qn: int | None = None,
    audio: int | None = None,
    video_index: int | None = Query(None, ge=0, le=2),
    audio_index: int | None = Query(None, ge=0, le=2),
    bangumi: bool = False,
    ep_id: int = Query(0, ge=0),
):
    bvid = video_service.parse_bvid(bvid)
    settings = _settings(request)
    play = await video_service.get_playurl(_bili(request), settings, bvid, cid, qn=qn, bangumi=bangumi, ep_id=ep_id)
    if not play.get("dash"):
        raise HTTPException(
            status_code=409, detail={"code": "no_dash", "message": "该视频没有 DASH 流，请使用兼容模式"}
        )
    videos = play.get("qualities") or []
    if not videos:
        raise HTTPException(status_code=409, detail={"code": "no_dash", "message": "没有可用的视频流"})

    wanted = int(qn or 0)
    pool = videos
    if wanted:
        exact = [v for v in videos if int(v["id"]) == wanted]
        lower = [v for v in videos if int(v["id"]) <= wanted]
        pool = exact or sorted(lower, key=lambda v: int(v["id"]), reverse=True)[:1] or videos
        pool = pool[:1]
    chosen_video = next((v for v in pool if int(v["id"]) == wanted), pool[0])
    audios = play.get("audios") or []
    chosen_audio = None
    if audios:
        chosen_audio = next((a for a in audios if audio and int(a["id"]) == int(audio)), audios[0])
    duration = max(1, int(play.get("duration") or chosen_video.get("duration") or 0))
    e = saxutils.escape

    def representation(rep: dict[str, Any], kind: str, candidate_index: int | None = None) -> str:
        if rep.get("indexRange") in ("0-0", "", None):
            return ""
        attrs = [
            f'id="{kind}-{rep["id"]}-{rep.get("bandwidth", 0)}"',
            f'bandwidth="{int(rep.get("bandwidth") or 512000)}"',
            f'codecs="{e(str(rep.get("codecs") or ("mp4a.40.2" if kind == "audio" else "avc1.64001f")))}"',
        ]
        if kind == "video":
            attrs += [
                f'width="{int(rep.get("width") or 0)}"',
                f'height="{int(rep.get("height") or 0)}"',
                f'frameRate="{int(rep.get("fps") or 30)}"',
            ]
        else:
            attrs.append('audioSamplingRate="44100"')
        init = rep.get("initRange") or "0-0"
        index = rep.get("indexRange") or "0-0"
        urls = _stream_candidates(rep)
        if candidate_index is not None:
            urls = urls[candidate_index : candidate_index + 1]
        if not urls:
            return ""
        base_urls = "".join(f"<BaseURL>{e(url)}</BaseURL>" for url in urls)
        return (
            f"<Representation {' '.join(attrs)}>"
            + base_urls
            + f'<SegmentBase indexRange="{e(index)}"><Initialization range="{e(init)}"/></SegmentBase>'
            + "</Representation>"
        )

    video_reps = [representation(v, "video", video_index) for v in pool]
    video_reps = [r for r in video_reps if r]
    if not video_reps:
        raise HTTPException(status_code=409, detail={"code": "no_dash", "message": "视频流缺少字节范围信息"})
    audio_reps = []
    if chosen_audio:
        audio_reps = [representation(chosen_audio, "audio", audio_index)]
        if not audio_reps[0]:
            if audio_index is None:
                alt = next((a for a in audios if a.get("indexRange") not in ("0-0", "", None)), None)
                audio_reps = [representation(alt, "audio")] if alt else []
            else:
                audio_reps = []
    audio_set = (
        '<AdaptationSet mimeType="audio/mp4" segmentAlignment="true" startWithSAP="1" lang="und">'
        + "".join(audio_reps)
        + "</AdaptationSet>"
        if audio_reps
        else ""
    )
    mpd = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" '
        f'mediaPresentationDuration="PT{duration}S" minBufferTime="PT1.5S" '
        'profiles="urn:mpeg:dash:profile:isoff-on-demand:2011">'
        "<Period>"
        '<AdaptationSet mimeType="video/mp4" segmentAlignment="true" startWithSAP="1" '
        'subsegmentAlignment="true" subsegmentStartsWithSAP="1">'
        + "".join(video_reps)
        + "</AdaptationSet>"
        + audio_set
        + "</Period></MPD>"
    )
    return Response(mpd, media_type="application/dash+xml", headers={"cache-control": "no-store"})


@router.get("/user/{mid}")
async def user_profile(request: Request, mid: int):
    return await user_service.get_profile(_bili(request), mid)


@router.get("/user/{mid}/videos")
async def user_videos(
    request: Request,
    mid: int,
    page: int = Query(1, ge=1, le=10000),
    order: str = "pubdate",
    lastAid: int = 0,
):
    profile: dict[str, Any] = {}
    if page == 1:
        try:
            profile = await user_service.get_profile(_bili(request), mid)
        except BiliError:
            profile = {}
    return await user_service.get_videos(_bili(request), mid, page=page, order=order, last_aid=lastAid, profile=profile)


@router.get("/user/{mid}/playlists")
async def user_playlists(request: Request, mid: int):
    return await user_service.get_collections(_bili(request), mid)


@router.get("/playlist/{kind}/{pid}")
async def playlist_detail(
    request: Request,
    kind: str,
    pid: str,
    mid: int = 0,
    page: int = Query(1, ge=1, le=10000),
):
    client = _bili(request)
    try:
        playlist_id = int(pid)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail={"code": "invalid_playlist_id", "message": "收藏夹 ID 无效"}
        ) from exc
    if playlist_id <= 0:
        raise HTTPException(status_code=422, detail={"code": "invalid_playlist_id", "message": "收藏夹 ID 无效"})
    if kind == "fav":
        return await playlist_service.get_fav(client, playlist_id, page)
    if kind == "season":
        if not mid:
            raise HTTPException(status_code=400, detail={"code": "missing_mid", "message": "缺少 UP 主 ID"})
        return await playlist_service.get_season(client, mid, playlist_id, page)
    if kind == "series":
        if not mid:
            raise HTTPException(status_code=400, detail={"code": "missing_mid", "message": "缺少 UP 主 ID"})
        return await playlist_service.get_series(client, mid, playlist_id, page)
    raise HTTPException(status_code=404, detail={"code": "not_found", "message": "未知的收藏夹类型"})


@router.get("/fav/folders")
async def fav_folders(request: Request):
    return {"items": await playlist_service.get_my_fav_folders(_bili(request))}


@router.get("/bangumi/timeline", description="番剧/国创更新表（未登录可用）。")
async def bangumi_timeline(
    request: Request,
    types: str = Query("1", description="1=番剧，2=国创，可用逗号组合"),
    before: int = Query(0, ge=0, le=7),
    after: int = Query(3, ge=0, le=7),
):

    return await bangumi_service.get_timeline(_bili(request), before=before, after=after, types=types)


@router.get("/bangumi/{season_id}")
async def bangumi_season(request: Request, season_id: int, ep: int | None = None):
    return await bangumi_service.get_season(_bili(request), season_id=season_id, ep_id=ep)


@router.get("/bangumi/ep/{ep_id}")
async def bangumi_episode(request: Request, ep_id: int):
    return await bangumi_service.get_season(_bili(request), ep_id=ep_id)


@router.get("/live/{room_id}")
async def live_room(
    request: Request,
    room_id: int,
    qn: int | None = Query(
        None,
        ge=0,
        description=(
            "qn 可选，用于切换画质（10000=原画、400=蓝光、250=超清、150=高清、80=流畅），缺省 10000；"
            "未登录时 B 站会把画质限制在上限（通常 250=超清/720P），服务端按上限降级并返回提示。"
        ),
    ),
):
    return await live_service.get_room(_bili(request), _settings(request), room_id, qn=qn)


@router.get("/live/{room_id}/danmaku-info")
async def live_danmaku_info(request: Request, room_id: int):
    return await live_service.get_danmu_info(_bili(request), room_id)


@router.get("/resolve")
async def resolve_link(request: Request, url: str):
    return await linkhandler.resolve(_bili(request), url)
