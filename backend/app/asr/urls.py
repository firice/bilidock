from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def normalize_openai_base_url(value: str) -> str:
    """Normalize an OpenAI-compatible service root for /v1 endpoints."""

    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    # A bare host such as https://api.openai.com is the common shorthand.
    # Preserve non-root paths because gateways often expose /compatible-mode/v1
    # or /api/paas/v4 rather than the literal /v1 path.
    if parts.scheme and parts.netloc and parts.path in ("", "/"):
        return urlunsplit((parts.scheme, parts.netloc, "/v1", parts.query, ""))
    return text
