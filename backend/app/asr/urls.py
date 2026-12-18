from __future__ import annotations

from urllib.parse import urlunsplit

from ..url_security import UnsafeUrl, split_safe_url, validate_remote_url


def normalize_openai_base_url(value: str) -> str:
    """Normalize an OpenAI-compatible service root for /v1 endpoints."""

    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    try:
        parts = split_safe_url(text)
    except UnsafeUrl:
        return ""
    # A bare host such as https://api.openai.com is the common shorthand.
    # Preserve non-root paths because gateways often expose /compatible-mode/v1
    # or /api/paas/v4 rather than the literal /v1 path.
    if parts.scheme and parts.netloc and parts.path in ("", "/"):
        return urlunsplit((parts.scheme, parts.netloc, "/v1", parts.query, ""))
    return text


async def validate_openai_base_url(value: str | None, *, allow_private: bool = False) -> str:
    base = normalize_openai_base_url(value or "")
    if not base:
        raise UnsafeUrl("OpenAI 兼容接口地址无效")
    parts = await validate_remote_url(base, allow_private=allow_private)
    if parts.scheme != "https" and not allow_private:
        raise UnsafeUrl("OpenAI 兼容接口必须使用 HTTPS")
    return base
