from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from swagger_ui_bundle import swagger_ui_path

from .asr.manager import AsrManager
from .auth import (
    APP_TOKEN_HEADER,
    AuthError,
    AuthManager,
    enforce_request,
    error_response,
)
from .bili.client import BiliClient
from .bili.errors import BiliError
from .cast import CastService
from .config import Settings, get_settings
from .docs_page import SWAGGER_STATIC_URL, render_api_docs_page, swagger_ui_page
from .downloads import Downloads
from .jobs import JobManager
from .routers import asr_api, bili_api, cast_api, download_api, live_ws, maintenance_api, system_api
from .store import get_store

logger = logging.getLogger("bilidock")


class UTF8JSONResponse(JSONResponse):
    def init_headers(self, headers: Mapping[str, str] | None = None) -> None:
        super().init_headers(headers)
        self.headers["content-type"] = "application/json; charset=utf-8"


def _frontend_dist() -> Path:
    env = os.environ.get("BILIDOCK_FRONTEND_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = get_settings()
    settings.ensure_dirs()
    store = get_store(settings)
    store.fail_interrupted_jobs()
    client = BiliClient(settings, store)
    await client.init()
    jobs = JobManager(store, max_workers=max(2, settings.asr_workers + 1))
    asr = AsrManager(settings, client, store, jobs)
    cast = CastService(settings, client)
    downloads = Downloads(settings, client, store, jobs, cast_provider=lambda: cast)
    app.state.settings = settings
    app.state.store = store
    app.state.bili = client
    app.state.jobs = jobs
    app.state.downloads = downloads
    app.state.asr = asr
    app.state.cast = cast
    logger.info("%s %s ready, logged in=%s", settings.app_name, settings.version, client.logged_in)
    try:
        yield
    finally:
        cast.close_all()
        jobs.shutdown()
        await client.close()


def _error(code: str | int, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app = FastAPI(
        title=settings.app_name,
        version=settings.version,
        description=(
            "BiliDock —— 自托管的 B 站 Web 客户端，内置音频转 ASR 与字幕导出。\n\n"
            "- 交互式文档：[/docs](/docs) · 接口速查：[/api-docs](/api-docs) · "
            "OpenAPI：[/openapi.json](/openapi.json)\n"
            "- Agent 能力清单：[/api/agent/manifest](/api/agent/manifest)\n"
            "- 命令行：docker compose exec bilidock python -m app.cli --help\n"
            "- 所有列表接口返回同源代理后的封面/媒体 URL，可直接嵌入网页。"
        ),
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        default_response_class=UTF8JSONResponse,
        openapi_tags=[
            {
                "name": "bilibili",
                "description": "推荐、热门、搜索、视频详情/播放/弹幕/字幕、UP 主、合集、番剧、直播",
            },
            {"name": "download", "description": "视频/音频下载任务与批量下载"},
            {"name": "asr", "description": "音频转写、翻译、摘要、字幕导出"},
            {"name": "system", "description": "健康检查、设置、登录、历史、收藏、Agent 清单"},
            {"name": "maintenance", "description": "存储统计、数据清理、重置设置与 WebView 重置"},
            {"name": "media", "description": "同源媒体/图片代理与签名地址"},
            {"name": "live", "description": "直播间实时弹幕（WebSocket）"},
        ],
    )

    app.openapi_version = "3.0.3"

    def openapi_with_error_envelope():
        schema = FastAPI.openapi(app)
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        components["ErrorEnvelope"] = {
            "type": "object",
            "required": ["error"],
            "properties": {
                "error": {
                    "type": "object",
                    "required": ["code", "message"],
                    "properties": {
                        "code": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
                        "message": {"type": "string"},
                    },
                }
            },
        }
        error_ref = {"$ref": "#/components/schemas/ErrorEnvelope"}
        error_responses = {
            400: "请求或上游参数错误",
            401: "需要应用登录",
            403: "签名、CSRF 或权限错误",
            404: "资源不存在",
            409: "资源或任务尚未就绪",
            413: "上传内容过大",
            422: "请求参数不正确",
            502: "上游服务失败",
        }

        def error_response(description: str) -> dict:
            return {
                "description": description,
                "content": {"application/json": {"schema": error_ref}},
            }

        for path_item in schema.get("paths", {}).values():
            for operation in path_item.values():
                if not isinstance(operation, dict):
                    continue
                responses = operation.setdefault("responses", {})
                for status_code, description in error_responses.items():
                    responses.setdefault(str(status_code), error_response(description))

        for path_item in schema.get("paths", {}).values():
            for operation in path_item.values():
                if not isinstance(operation, dict):
                    continue
                response = operation.get("responses", {}).get("422")
                if response is not None:
                    operation["responses"]["422"] = {
                        "description": "请求参数不正确",
                        "content": {"application/json": {"schema": error_ref}},
                    }
        components.pop("HTTPValidationError", None)
        components.pop("ValidationError", None)
        app.openapi_schema = schema
        return schema

    app.openapi = openapi_with_error_envelope
    auth = AuthManager()
    app.state.auth = auth

    @app.middleware("http")
    async def application_auth(request: Request, call_next):
        try:
            await enforce_request(request, auth)
        except AuthError as exc:
            return error_response(exc)
        return await call_next(request)

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["content-range", "accept-ranges", "content-length"],
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.exception_handler(BiliError)
    async def bili_error_handler(request: Request, exc: BiliError):
        return UTF8JSONResponse(status_code=exc.status, content=_error(exc.code, exc.message))

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, exc: HTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            return UTF8JSONResponse(
                status_code=exc.status_code,
                content=_error(detail.get("code", "http_error"), detail.get("message") or str(detail)),
            )
        return UTF8JSONResponse(status_code=exc.status_code, content=_error("http_error", str(detail)))

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        return UTF8JSONResponse(status_code=422, content=_error("validation", "请求参数不正确"))

    @app.exception_handler(ValueError)
    async def value_error_handler(request: Request, exc: ValueError):
        return UTF8JSONResponse(status_code=400, content=_error("bad_request", str(exc)))

    @app.get("/api/auth/bootstrap", include_in_schema=False)
    async def auth_bootstrap(request: Request):
        current_settings = auth.settings(request)
        session = auth.session(request, current_settings)
        session_cookie: str | None = None
        if session is None or not auth.has_csrf_cookie(request, session):
            session_cookie, session = auth.new_session(current_settings)
        response = UTF8JSONResponse(
            {
                "authDisabled": auth.disabled(current_settings),
                "authenticated": True,
                "csrfToken": session.csrf_token,
            }
        )
        if session_cookie is not None:
            auth.set_session_cookies(response, current_settings, session_cookie, session)
        response.headers["cache-control"] = "no-store"
        return response

    @app.post("/api/auth/session", include_in_schema=False)
    async def auth_session(request: Request):
        current_settings = auth.settings(request)
        if auth.disabled(current_settings):
            response = UTF8JSONResponse({"authenticated": True, "authDisabled": True})
            session_cookie, session = auth.new_session(current_settings)
            auth.set_session_cookies(response, current_settings, session_cookie, session)
            return response
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        candidate = (
            request.headers.get(APP_TOKEN_HEADER)
            or request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
            or payload.get("token")
            or payload.get("appToken")
        )
        if not auth.valid_app_token(current_settings, candidate):
            return error_response(AuthError(401, "invalid_app_token", "应用令牌无效"))
        session_cookie, session = auth.new_session(current_settings)
        response = UTF8JSONResponse(
            {
                "authenticated": True,
                "expiresAt": session.expires_at,
                "csrfToken": session.csrf_token,
            }
        )
        auth.set_session_cookies(response, current_settings, session_cookie, session)
        return response

    app.include_router(system_api.router)
    app.include_router(maintenance_api.router)
    app.include_router(bili_api.router)
    app.include_router(asr_api.router)
    app.include_router(download_api.router)
    app.include_router(live_ws.router)
    app.include_router(cast_api.router)

    from .media import router as media_router

    app.include_router(media_router)

    app.mount(SWAGGER_STATIC_URL, StaticFiles(directory=swagger_ui_path), name="swagger-ui")

    @app.get("/openapi.json", include_in_schema=False)
    async def openapi_json():
        return UTF8JSONResponse(app.openapi())

    @app.get("/docs", include_in_schema=False)
    async def swagger_docs():
        return HTMLResponse(swagger_ui_page(openapi_url="/openapi.json", title=settings.app_name))

    @app.get("/api-docs", include_in_schema=False)
    async def api_docs():
        return HTMLResponse(render_api_docs_page(app.openapi(), title=settings.app_name))

    @app.get("/redoc", include_in_schema=False)
    async def redoc_docs():

        return RedirectResponse("/api-docs", status_code=307)

    dist = _frontend_dist()
    assets = dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/", include_in_schema=False)
    async def index():
        index_file = dist / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        return HTMLResponse(
            "<h1>BiliDock</h1><p>前端尚未构建。请运行 <code>cd frontend && pnpm install && pnpm build</code>，"
            "或使用 Docker 镜像。API 文档：<a href='/api-docs'>/api-docs</a> · "
            "<a href='/docs'>/docs</a></p>"
        )

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        if full_path.startswith(("api/", "api-docs", "media", "img/", "ws/", "docs", "static/", "openapi.json")):
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "接口不存在"})
        candidate = dist / full_path
        if candidate.is_file():
            return FileResponse(candidate)
        index_file = dist / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "页面不存在"})

    return app


app = create_app()
