from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Body, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

from .. import runtime_settings
from ..asr import translate_providers as providers_mod
from ..bili.errors import BiliError
from ..bili.video import DEFAULT_SPONSOR_CATEGORIES, SPONSOR_CATEGORIES, SPONSOR_SERVER
from ..config import Settings
from ..media_token import normalise_image_url
from ..store import Store

router = APIRouter(prefix="/api", tags=["system"])

DEFAULT_PREFS = {
    "quality": 120,
    "audioQuality": 0,
    "danmaku": True,
    "danmakuOpacity": 0.85,
    "danmakuFontSize": 25,
    "danmakuSpeed": 1.0,
    "danmakuArea": 0.5,
    "autoplay": True,
    "skipSponsor": True,
    "sponsorCategories": list(DEFAULT_SPONSOR_CATEGORIES),
    "sponsorServers": [SPONSOR_SERVER],
    "playbackSpeed": 1.0,
    "skipSilence": False,
    "silenceDb": -32.0,
    "silenceMin": 0.8,
    "preferCodec": "avc",
    "theme": "dark",
    "defaultTab": "comments",
    "asrLanguage": "auto",
    "asrModel": "",
    "asrTranslateTo": "",
    "blockKeywords": "",
    "blockUploaders": "",
}


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _store(request: Request) -> Store:
    return request.app.state.store


def _prefs(store: Store) -> dict[str, Any]:
    saved = store.get("prefs") or {}
    return {**DEFAULT_PREFS, **(saved if isinstance(saved, dict) else {})}


def _normalise_cover(item: dict[str, Any], settings: Settings) -> dict[str, Any]:
    result = dict(item)
    result["cover"] = normalise_image_url(result.get("cover"), settings.secret_key)
    return result


def _normalise_playlist(item: dict[str, Any], settings: Settings) -> dict[str, Any]:
    result = dict(item)
    if "items" in item:
        result["items"] = [_normalise_cover(row, settings) for row in (item.get("items") or [])]
    return result


class PrefsUpdate(BaseModel):
    quality: int | None = Field(default=None, ge=6, le=127)
    audioQuality: int | None = None
    danmaku: bool | None = None
    danmakuOpacity: float | None = Field(default=None, ge=0, le=1)
    danmakuFontSize: int | None = Field(default=None, ge=10, le=60)
    danmakuSpeed: float | None = Field(default=None, ge=0.3, le=2.0)
    danmakuArea: float | None = Field(default=None, ge=0.1, le=1.0)
    autoplay: bool | None = None
    skipSponsor: bool | None = None
    sponsorCategories: list[str] | None = Field(default=None, max_length=len(SPONSOR_CATEGORIES))
    sponsorServers: list[str] | None = Field(default=None, max_length=10)
    playbackSpeed: float | None = Field(default=None, ge=0.25, le=4)
    skipSilence: bool | None = None
    silenceDb: float | None = Field(default=None, ge=-80, le=-5)
    silenceMin: float | None = Field(default=None, ge=0.2, le=10)
    preferCodec: str | None = None
    theme: str | None = None
    defaultTab: str | None = None
    asrLanguage: str | None = None
    asrModel: str | None = None
    asrTranslateTo: str | None = None
    blockKeywords: str | None = None
    blockUploaders: str | None = None

    @field_validator("sponsorCategories")
    @classmethod
    def validate_sponsor_categories(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        unknown = sorted(set(value) - set(SPONSOR_CATEGORIES))
        if unknown:
            raise ValueError(f"未知的标记过滤类型: {', '.join(unknown)}")
        return list(dict.fromkeys(value))

    @field_validator("sponsorServers")
    @classmethod
    def validate_sponsor_servers(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        endpoints = []
        seen = set()
        for raw in value:
            endpoint = raw.strip().rstrip("/")
            try:
                parsed = urlsplit(endpoint)
                if parsed.port is not None and not 1 <= parsed.port <= 65535:
                    raise ValueError("端口号无效")
            except ValueError as exc:
                raise ValueError("服务器地址格式无效") from exc
            if (
                len(endpoint) > 2048
                or parsed.scheme.lower() not in {"http", "https"}
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or any(char.isspace() for char in endpoint)
            ):
                raise ValueError("服务器地址必须是有效的 HTTP 或 HTTPS URL，且不能包含用户名或密码")
            key = endpoint.casefold()
            if key not in seen:
                seen.add(key)
                endpoints.append(endpoint)
        return endpoints


class CookiePayload(BaseModel):
    sessdata: str = ""
    bili_jct: str = ""
    dede_user_id: str = ""
    buvid3: str = ""
    cookie: str = ""


class HistoryPayload(BaseModel):
    bvid: str
    cid: int = 0
    page: int = 1
    ep: str | None = None
    bangumi: bool = False
    title: str = ""
    cover: str | None = None
    owner_name: str | None = None
    owner_mid: int | None = None
    duration: int = 0
    progress: float = 0


class FavoritePayload(BaseModel):
    bvid: str
    cid: int = 0
    ep: str | None = None
    bangumi: bool = False
    title: str = ""
    cover: str | None = None
    duration: int = 0
    owner: dict[str, Any] | None = None


class PlaylistPayload(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    is_default: bool = False


class PlaylistUpdatePayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    is_default: bool | None = None


class PlaylistItemPayload(BaseModel):
    bvid: str
    cid: int = 0
    ep: str | None = None
    bangumi: bool = False
    title: str = ""
    cover: str | None = None
    owner_name: str | None = None
    owner_mid: int | None = None
    duration: int = 0
    meta: dict[str, Any] = {}


def _parse_cookie_string(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in text.replace("\n", ";").split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key, value = key.strip(), value.strip()
        if key:
            out[key] = value
    return out


@router.get("/health")
async def health(request: Request):
    settings = _settings(request)
    store = _store(request)
    ffmpeg = shutil.which(settings.ffmpeg_bin) or (
        Path(settings.ffmpeg_bin).exists() if "/" in settings.ffmpeg_bin else None
    )
    ffprobe = shutil.which(settings.ffprobe_bin) or (
        Path(settings.ffprobe_bin).exists() if "/" in settings.ffprobe_bin else None
    )

    asr = runtime_settings.probe(settings, store)
    return {
        "ok": True,
        "name": settings.app_name,
        "version": settings.version,
        "ffmpeg": bool(ffmpeg),
        "ffprobe": bool(ffprobe),
        "asr": {
            "provider": asr["provider"],
            "model": asr["model"],
            "available": asr["available"],
            "reason": asr["reason"],
        },
    }


@router.get("/settings")
async def get_settings(request: Request):
    client = request.app.state.bili
    store = _store(request)
    settings = _settings(request)
    effective = runtime_settings.resolve(settings, store)
    try:
        user = await client.account_info()
    except BiliError:
        user = {"loggedIn": client.logged_in}
    return {
        "version": settings.version,
        "loggedIn": user.get("loggedIn", False),
        "user": user,
        "prefs": _prefs(store),
        "asr": runtime_settings.describe(settings, store),
        "features": {
            "sponsorblock": True,
            "danmaku": True,
            "live": True,
            "bangumi": True,
            "asr": (effective.asr_provider or "none") != "none",
        },
    }


@router.put("/settings")
async def put_settings(request: Request, payload: PrefsUpdate):
    store = _store(request)
    current = _prefs(store)
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    current.update(updates)
    store.set("prefs", current)
    return {"prefs": current}


class AsrProbePayload(BaseModel):
    provider: str = ""


@router.post(
    "/settings/asr",
    description="保存 ASR 引擎 / OpenAI 兼容 / 翻译模型配置，返回与 GET /api/settings 相同的 asr 段。 请求体可以是任意子集；密钥字段传空字符串表示「不改动」，显式传 null 才清空。",
)
async def save_asr_settings(request: Request, payload: dict[str, Any] | None = Body(default=None)):

    store = _store(request)
    runtime_settings.save_overrides(store, payload or {})
    return runtime_settings.describe(_settings(request), store)


@router.post(
    "/settings/translate/test", description="用当前保存的翻译引擎真的翻一句，确认通道可达（免 Key 通道尤其需要）。"
)
async def test_translate_settings(request: Request):

    settings = runtime_settings.resolve(_settings(request), _store(request))
    provider = (settings.translate_provider or "bilibili").lower()
    sample = "这是一次翻译测试"
    try:
        async with httpx.AsyncClient() as client:
            out = await providers_mod.translate(
                client,
                provider,
                [sample],
                "zh",
                "en",
                api_base=settings.translate_api_base,
                api_key=settings.translate_api_key,
                model=settings.translate_model,
                allow_private=bool(getattr(settings, "allow_private_ai_endpoints", False)),
                timeout=20.0,
            )
    except providers_mod.ProviderError as exc:
        return {"provider": provider, "ok": False, "error": exc.message}
    except Exception as exc:
        return {"provider": provider, "ok": False, "error": str(exc)}
    text = (out[0] if out else "") or ""
    return {
        "provider": provider,
        "ok": bool(text and text != sample),
        "source": sample,
        "translated": text,
    }


@router.post("/settings/asr/test", description="用当前已保存的配置探测引擎是否可用（只看本地条件，不发网络请求）。")
async def test_asr_settings(request: Request, payload: AsrProbePayload | None = None):

    provider = (payload.provider if payload else "") or ""
    return runtime_settings.probe(_settings(request), _store(request), provider or None)


@router.post("/auth/cookie")
async def login_cookie(request: Request, payload: CookiePayload):
    client = request.app.state.bili
    cookies: dict[str, str] = {}
    if payload.cookie.strip():
        cookies.update(_parse_cookie_string(payload.cookie))
    if payload.sessdata:
        cookies["SESSDATA"] = payload.sessdata.strip()
    if payload.bili_jct:
        cookies["bili_jct"] = payload.bili_jct.strip()
    if payload.dede_user_id:
        cookies["DedeUserID"] = payload.dede_user_id.strip()
    if payload.buvid3:
        cookies["buvid3"] = payload.buvid3.strip()
    if not cookies.get("SESSDATA"):
        raise HTTPException(status_code=400, detail={"code": "missing_sessdata", "message": "请填写 SESSDATA"})
    client.set_user_cookies(cookies)
    try:
        user = await client.account_info()
    except Exception as exc:
        client.clear_user_cookies()
        raise HTTPException(
            status_code=400, detail={"code": "verify_failed", "message": f"Cookie 校验失败: {exc}"}
        ) from exc
    if not user.get("loggedIn"):
        client.clear_user_cookies()
        raise HTTPException(status_code=400, detail={"code": "not_logged_in", "message": "Cookie 无效或已过期"})
    return {"user": user}


@router.post("/auth/logout")
async def logout(request: Request):
    request.app.state.bili.clear_user_cookies()
    return {"ok": True}


@router.get("/me")
async def me(request: Request):
    return await request.app.state.bili.account_info()


@router.get("/history")
async def history(request: Request, limit: int = Query(200, ge=1, le=1000)):
    store = _store(request)
    settings = _settings(request)
    return {
        "items": [_normalise_cover(item, settings) for item in store.list_history(limit)],
        "total": store.count("history"),
    }


@router.post("/history")
async def save_history(request: Request, payload: HistoryPayload):
    _store(request).put_history(payload.model_dump())
    return {"ok": True}


@router.delete("/history/{bvid}")
async def delete_history(request: Request, bvid: str):
    _store(request).delete_history(bvid)
    return {"ok": True}


@router.delete("/history")
async def clear_history(request: Request):
    _store(request).delete_history()
    return {"ok": True}


@router.get("/favorites")
async def favorites(request: Request):
    settings = _settings(request)
    return {"items": [_normalise_cover(item, settings) for item in _store(request).list_favorites()]}


@router.post("/favorites")
async def add_favorite(request: Request, payload: FavoritePayload):
    owner = payload.owner or {}
    _store(request).add_favorite(
        {
            "bvid": payload.bvid,
            "title": payload.title,
            "cover": payload.cover,
            "owner_name": owner.get("name"),
            "duration": payload.duration,
            "meta": {"owner": owner, "cid": payload.cid, "ep": payload.ep, "bangumi": payload.bangumi},
        }
    )
    return {"ok": True, "isFavorite": True}


@router.delete("/favorites/{bvid}")
async def remove_favorite(request: Request, bvid: str):
    _store(request).remove_favorite(bvid)
    return {"ok": True, "isFavorite": False}


AGENT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "bilibili_search",
            "description": "搜索 B 站视频、UP 主/频道、直播、番剧/影视、专栏或话题。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "关键词"},
                    "type": {
                        "type": "string",
                        "enum": ["video", "user", "channel", "live", "bangumi", "album", "movie", "article", "topic"],
                        "default": "video",
                    },
                    "page": {"type": "integer", "default": 1},
                    "order": {"type": "string", "enum": ["totalrank", "click", "pubdate", "dm", "scores", "stow"]},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bilibili_video_info",
            "description": "获取视频标题、UP 主、分P、统计与相关推荐。target 可以是 BV 号或任意 B 站链接。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "page": {"type": "integer", "default": 1},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bilibili_list_formats",
            "description": "列出视频所有可选清晰度（qn）与音轨（audio id），用于选择下载参数。",
            "parameters": {
                "type": "object",
                "properties": {"target": {"type": "string"}, "page": {"type": "integer", "default": 1}},
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bilibili_download",
            "description": "创建视频/音频下载任务；服务端用 ffmpeg 合并 DASH 音视频。返回 job id，轮询 /api/download/jobs/{id}。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "qn": {"type": "integer", "description": "视频清晰度，如 120/80/64/32"},
                    "audio_qn": {"type": "integer", "description": "音轨 id，如 30280"},
                    "kind": {"type": "string", "enum": ["video", "audio"], "default": "video"},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bilibili_transcribe",
            "description": "对视频音轨做语音识别（ASR），可翻译/摘要。返回 job id，用 /api/asr/jobs/{id} 获取时间轴字幕。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "language": {"type": "string", "enum": ["auto", "zh", "en", "ja", "ko"]},
                    "translate_to": {"type": "string", "enum": ["", "zh", "en", "ja", "ko"]},
                    "summary": {"type": "boolean"},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bilibili_transcript",
            "description": "读取已完成的 ASR 任务，返回带时间戳的转写或字幕文件地址。",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string"},
                    "format": {"type": "string", "enum": ["json", "srt", "vtt", "ass", "txt"]},
                },
                "required": ["job_id"],
            },
        },
    },
]


@router.get("/playlists")
async def playlists(request: Request):
    settings = _settings(request)
    return {"items": [_normalise_playlist(item, settings) for item in _store(request).list_playlists()]}


@router.post("/playlists")
async def create_playlist(request: Request, payload: PlaylistPayload):
    try:
        return _store(request).create_playlist(payload.name, payload.is_default)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_playlist", "message": str(exc)}) from exc
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            raise HTTPException(
                status_code=409, detail={"code": "playlist_exists", "message": "列表名称已存在"}
            ) from exc
        raise


@router.get("/playlists/{playlist_id}")
async def playlist(request: Request, playlist_id: int):
    item = _store(request).get_playlist(playlist_id)
    if not item:
        raise HTTPException(status_code=404, detail={"code": "playlist_not_found", "message": "列表不存在"})
    return _normalise_playlist(item, _settings(request))


@router.patch("/playlists/{playlist_id}")
async def update_playlist(request: Request, playlist_id: int, payload: PlaylistUpdatePayload):
    try:
        item = _store(request).update_playlist(playlist_id, payload.name, payload.is_default)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_playlist", "message": str(exc)}) from exc
    if not item:
        raise HTTPException(status_code=404, detail={"code": "playlist_not_found", "message": "列表不存在"})
    return _normalise_playlist(item, _settings(request))


@router.delete("/playlists/{playlist_id}")
async def delete_playlist(request: Request, playlist_id: int):
    if not _store(request).delete_playlist(playlist_id):
        raise HTTPException(status_code=404, detail={"code": "playlist_not_found", "message": "列表不存在"})
    return {"ok": True}


@router.post("/playlists/{playlist_id}/items")
async def add_playlist_item(request: Request, playlist_id: int, payload: PlaylistItemPayload):
    try:
        item = _store(request).add_playlist_item(playlist_id, payload.model_dump())
        return _normalise_cover(item, _settings(request))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail={"code": "playlist_not_found", "message": "列表不存在"}) from exc


@router.delete("/playlists/{playlist_id}/items/{bvid}")
async def remove_playlist_item(
    request: Request, playlist_id: int, bvid: str, cid: int = Query(0, ge=0), ep: str | None = None
):
    if not _store(request).remove_playlist_item(playlist_id, bvid, cid, ep):
        raise HTTPException(status_code=404, detail={"code": "playlist_item_not_found", "message": "条目不存在"})
    return {"ok": True}


@router.get("/agent/manifest")
async def agent_manifest(request: Request):
    settings = _settings(request)
    return {
        "name": settings.app_name,
        "version": settings.version,
        "description": "自托管 B 站客户端与音频转写服务，提供 REST/SSE/WebSocket API。",
        "openapi": "/openapi.json",
        "docs": "/docs",
        "health": "/api/health",
        "auth": {
            "type": "app-token-or-session",
            "header": "X-BiliDock-App-Token",
            "note": "浏览器使用会话 Cookie；直接调用 Agent API 时携带数据目录中的 app.token。",
        },
        "cli": {
            "command": "python -m app.cli",
            "docker": "docker compose exec bilidock python -m app.cli --help",
            "examples": [
                "python -m app.cli search '关键词' --json",
                "python -m app.cli formats BV1xx411c7mD --json",
                "python -m app.cli download BV1xx411c7mD --qn 80 --json",
                "python -m app.cli asr BV1xx411c7mD --language zh --srt out.srt",
            ],
        },
        "workflows": [
            {
                "name": "search_download",
                "steps": [
                    "GET /api/search?q=...&type=video",
                    "GET /api/video/{bvid}/formats?cid={cid}",
                    "POST /api/download/jobs {bvid,cid,qn,audioQn,type}",
                    "GET /api/download/jobs/{id} → done",
                    "GET /api/download/jobs/{id}/file",
                ],
            },
            {
                "name": "video_to_transcript",
                "steps": [
                    "GET /api/video/{bvid} → cid",
                    "POST /api/asr/jobs {bvid,cid,language,translateTo,summary}",
                    "GET /api/asr/jobs/{id}/events (SSE) 或轮询",
                    "GET /api/asr/jobs/{id}/subtitle?format=srt",
                ],
            },
            {
                "name": "browse_collection",
                "steps": [
                    "GET /api/user/{mid}/playlists",
                    "GET /api/playlist/season/{id}?mid={mid}",
                    "POST /api/download/batch {kind:'season',id,mid,qn}",
                ],
            },
        ],
        "tools": AGENT_TOOLS,
    }


@router.get("/agent/tools")
async def agent_tools():
    return {"tools": AGENT_TOOLS}
