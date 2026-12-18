from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, Response

SESSION_COOKIE = "bilidock_session"
CSRF_COOKIE = "bilidock_csrf"
CSRF_HEADER = "X-CSRF-Token"
APP_TOKEN_HEADER = "X-BiliDock-App-Token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class AuthError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Session:
    csrf_token: str
    expires_at: int


def error_response(error: AuthError) -> JSONResponse:
    response = JSONResponse(
        {"error": {"code": error.code, "message": error.message}},
        status_code=error.status_code,
    )
    response.headers["cache-control"] = "no-store"
    return response


def _b64_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _secret(settings: Any) -> bytes:
    value = str(getattr(settings, "secret_key", "") or "")
    if not value:
        raise AuthError(503, "auth_unavailable", "应用密钥尚未就绪")
    return value.encode("utf-8")


def _normalise_origin(value: str) -> str | None:
    text = str(value or "").strip()
    if not text or text.lower() == "null":
        return None
    try:
        parsed = urlsplit(text)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return None
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    host = parsed.hostname.lower().rstrip(".")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def _referer_origin(value: str) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    return _normalise_origin(f"{parsed.scheme}://{parsed.netloc}")


def _forwarded_value(value: str | None) -> str:
    return (str(value or "").split(",", 1)[0]).strip()


def request_origin(request: Request, settings: Any) -> str | None:
    trust_proxy = bool(getattr(settings, "trust_proxy_headers", False))
    scheme = request.url.scheme
    host = request.headers.get("host") or request.url.netloc
    if trust_proxy:
        scheme = _forwarded_value(request.headers.get("x-forwarded-proto")) or scheme
        host = _forwarded_value(request.headers.get("x-forwarded-host")) or host
    return _normalise_origin(f"{scheme}://{host}")


def allowed_origins(request: Request, settings: Any) -> set[str]:
    values: set[str] = set()
    same = request_origin(request, settings)
    if same:
        values.add(same)
    configured = str(getattr(settings, "cors_origins", "") or "")
    for item in configured.split(","):
        origin = _normalise_origin(item)
        if origin:
            values.add(origin)
    return values


def validate_origin(request: Request, settings: Any) -> None:
    origins = allowed_origins(request, settings)
    origin_header = request.headers.get("origin")
    referer_header = request.headers.get("referer")
    supplied: list[str] = []
    if origin_header is not None:
        origin = _normalise_origin(origin_header)
        if not origin:
            raise AuthError(403, "csrf_origin_invalid", "请求来源无效")
        supplied.append(origin)
    if referer_header is not None:
        referer = _referer_origin(referer_header)
        if not referer:
            raise AuthError(403, "csrf_origin_invalid", "请求来源无效")
        supplied.append(referer)
    if not supplied:
        raise AuthError(403, "csrf_origin_missing", "缺少 Origin 或 Referer")
    if any(item not in origins for item in supplied):
        raise AuthError(403, "csrf_origin_invalid", "请求来源不受信任")


def _signature(secret: bytes, payload: str) -> str:
    return hmac.new(secret, payload.encode("ascii"), hashlib.sha256).hexdigest()


def _session_cookie(settings: Any, csrf_token: str, expires_at: int) -> str:
    nonce = secrets.token_urlsafe(24)
    payload = _b64_encode(f"{expires_at}.{csrf_token}.{nonce}".encode("ascii"))
    return f"{payload}.{_signature(_secret(settings), payload)}"


def _parse_session_cookie(settings: Any, value: str | None) -> Session | None:
    if not value or "." not in value:
        return None
    payload, signature = value.rsplit(".", 1)
    if not hmac.compare_digest(_signature(_secret(settings), payload), signature):
        return None
    try:
        decoded = _b64_decode(payload).decode("ascii")
        expiry_text, csrf_token, nonce = decoded.split(".", 2)
        expires_at = int(expiry_text)
    except (ValueError, UnicodeDecodeError, base64.binascii.Error):
        return None
    if not csrf_token or not nonce or expires_at <= int(time.time()):
        return None
    return Session(csrf_token=csrf_token, expires_at=expires_at)


class AuthManager:
    """Small stateless session manager backed by the application's secret key."""

    def settings(self, request: Request) -> Any:
        try:
            return request.app.state.settings
        except AttributeError as exc:
            raise AuthError(503, "auth_unavailable", "应用设置尚未就绪") from exc

    def disabled(self, settings: Any) -> bool:
        return bool(getattr(settings, "auth_disabled", False))

    def app_token(self, settings: Any) -> str:
        token = str(getattr(settings, "app_token", "") or "").strip()
        if not token:
            raise AuthError(503, "auth_unavailable", "应用令牌尚未就绪")
        return token

    def valid_app_token(self, settings: Any, candidate: str | None) -> bool:
        if not candidate:
            return False
        try:
            return hmac.compare_digest(self.app_token(settings), str(candidate).strip())
        except AuthError:
            return False

    def new_session(self, settings: Any) -> tuple[str, Session]:
        ttl = max(1, int(getattr(settings, "auth_session_ttl", 86400) or 86400))
        expires_at = int(time.time()) + ttl
        csrf_token = secrets.token_urlsafe(32)
        return _session_cookie(settings, csrf_token, expires_at), Session(csrf_token, expires_at)

    def session(self, request: Request, settings: Any) -> Session | None:
        return _parse_session_cookie(settings, request.cookies.get(SESSION_COOKIE))

    def require_session(self, request: Request, settings: Any) -> Session:
        current = self.session(request, settings)
        if current is None:
            raise AuthError(401, "auth_required", "需要应用登录")
        request.state.app_session = current
        return current

    def set_session_cookies(self, response: Response, settings: Any, session_cookie: str, session: Session) -> None:
        secure = bool(getattr(settings, "auth_cookie_secure", False))
        max_age = max(1, session.expires_at - int(time.time()))
        response.set_cookie(
            SESSION_COOKIE,
            session_cookie,
            max_age=max_age,
            httponly=True,
            secure=secure,
            samesite="lax",
            path="/",
        )
        response.set_cookie(
            CSRF_COOKIE,
            session.csrf_token,
            max_age=max_age,
            httponly=False,
            secure=secure,
            samesite="lax",
            path="/",
        )

    def clear_session_cookies(self, response: Response, settings: Any) -> None:
        secure = bool(getattr(settings, "auth_cookie_secure", False))
        response.delete_cookie(SESSION_COOKIE, secure=secure, samesite="lax", path="/")
        response.delete_cookie(CSRF_COOKIE, secure=secure, samesite="lax", path="/")

    def bootstrap_csrf_token(self, request: Request) -> str:
        return request.cookies.get(CSRF_COOKIE) or secrets.token_urlsafe(32)

    def set_bootstrap_csrf_cookie(
        self,
        response: Response,
        request: Request,
        settings: Any,
        token: str | None = None,
    ) -> str:
        current = request.cookies.get(CSRF_COOKIE)
        token = token or current or secrets.token_urlsafe(32)
        if not current or current != token:
            response.set_cookie(
                CSRF_COOKIE,
                token,
                max_age=max(1, int(getattr(settings, "auth_session_ttl", 86400) or 86400)),
                httponly=False,
                secure=bool(getattr(settings, "auth_cookie_secure", False)),
                samesite="lax",
                path="/",
            )
        return token


def is_api_path(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def is_public_path(request: Request) -> bool:
    path = request.url.path
    method = request.method.upper()
    if path == "/api/health" and method in {"GET", "HEAD"}:
        return True
    if path == "/api/auth/bootstrap" and method in {"GET", "HEAD"}:
        return True
    # Signed media and cast URLs are intentionally usable by a video element,
    # a TV, or another device that does not share the browser session.
    if method in {"GET", "HEAD"} and (
        path in {"/img", "/media", "/media/hls"}
        or path.startswith("/api/cast/")
    ):
        return True
    return path == "/api/auth/session" and method == "POST"


def is_session_login(request: Request) -> bool:
    return request.url.path == "/api/auth/session" and request.method.upper() == "POST"


def validate_csrf(request: Request, session: Session, settings: Any) -> None:
    validate_origin(request, settings)
    cookie = request.cookies.get(CSRF_COOKIE, "")
    header = request.headers.get(CSRF_HEADER) or request.headers.get("X-XSRF-TOKEN") or ""
    if not cookie or not header:
        raise AuthError(403, "csrf_required", "缺少 CSRF 令牌")
    if not hmac.compare_digest(cookie, header) or not hmac.compare_digest(cookie, session.csrf_token):
        raise AuthError(403, "csrf_invalid", "CSRF 令牌无效")


def validate_bootstrap_csrf(request: Request, settings: Any) -> None:
    validate_origin(request, settings)
    cookie = request.cookies.get(CSRF_COOKIE, "")
    header = request.headers.get(CSRF_HEADER) or request.headers.get("X-XSRF-TOKEN") or ""
    if not cookie or not header:
        raise AuthError(403, "csrf_required", "缺少 CSRF 令牌")
    if not hmac.compare_digest(cookie, header):
        raise AuthError(403, "csrf_invalid", "CSRF 令牌无效")


async def enforce_request(request: Request, manager: AuthManager) -> Session | None:
    if request.method.upper() == "OPTIONS" or not is_api_path(request.url.path):
        return None
    settings = manager.settings(request)
    if manager.disabled(settings):
        return None
    # Machine clients, including the documented agent API, authenticate with
    # the generated app token instead of first creating a browser session.
    candidate = (
        request.headers.get(APP_TOKEN_HEADER)
        or request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    )
    if manager.valid_app_token(settings, candidate):
        request.state.app_token_auth = True
        return None
    if is_public_path(request):
        if is_session_login(request):
            validate_bootstrap_csrf(request, settings)
        return None
    session = manager.require_session(request, settings)
    if request.method.upper() in UNSAFE_METHODS:
        validate_csrf(request, session, settings)
    return session
