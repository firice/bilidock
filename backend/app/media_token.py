from __future__ import annotations

import base64
import hashlib
import hmac
from urllib.parse import parse_qs, quote, urlsplit

from .url_security import UnsafeUrl, split_safe_url

ALLOWED_MEDIA_HOSTS = (
    "bilivideo.com",
    "bilivideo.cn",
    "akamaized.net",
    "mountaintoys.cn",
    "hdslb.com",
    "biliimg.com",
    "bilibiliimg.com",
    "bilibili.com",
    "biliapi.net",
    "szbdyd.com",
)
# Signed Bilibili playback streams can redirect through its China Mobile CDN
# partner. This list is used only by the dedicated signed Bilibili media route.
BILIBILI_MEDIA_HOSTS = (*ALLOWED_MEDIA_HOSTS, "yirujs.com")
BILIBILI_AUDIO_HOSTS = BILIBILI_MEDIA_HOSTS


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def sign(secret: str, value: str) -> str:
    return hmac.new(secret.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def is_allowed(url: str) -> bool:
    try:
        split_safe_url(url, allowed_hosts=ALLOWED_MEDIA_HOSTS)
    except UnsafeUrl:
        return False
    return True


def proxied(url: str, secret: str, *, endpoint: str = "/media") -> str:

    if not url:
        return ""
    token = _b64(url.encode("utf-8"))
    sig = sign(secret, url)
    return f"{endpoint}?u={token}&sig={sig}"


def bilibili_media_proxied(url: str, secret: str) -> str:
    return proxied(url, secret, endpoint="/media/bili")


def image_proxied(url: str, secret: str = "") -> str:
    if not url:
        return ""
    # Keep the helper's historical optional argument for callers that have not
    # migrated yet, but never emit an unsigned image proxy URL.
    if not secret:
        return ""
    token = _b64(url.encode("utf-8"))
    return f"/img?u={token}&sig={sign(secret, url)}"


def normalise_image_url(value: str | None, secret: str) -> str:
    """Return a signed proxy URL for persisted raw or legacy image URLs."""
    text = str(value or "").strip()
    if not text:
        return ""
    parts = urlsplit(text)
    if parts.path == "/img":
        query = parse_qs(parts.query)
        token = (query.get("u") or [""])[0]
        if not token:
            return ""
        try:
            text = decode(token)
        except ValueError:
            return ""
        parts = urlsplit(text)
    if parts.scheme in {"http", "https"}:
        return image_proxied(text, secret) if is_allowed(text) else ""
    return text


def verify(secret: str, url: str, sig: str) -> bool:
    if not url or not sig:
        return False
    return hmac.compare_digest(sign(secret, url), sig)


def decode(token: str) -> str:
    try:
        return _unb64(token).decode("utf-8")
    except Exception as exc:
        raise ValueError("invalid media token") from exc


def stream_proxy_url(url: str, secret: str) -> str:
    return proxied(url, secret, endpoint="/media")


def hls_proxy_url(url: str, secret: str) -> str:
    return proxied(url, secret, endpoint="/media/hls")


def audio_proxy_url(url: str, secret: str) -> str:
    return proxied(url, secret, endpoint="/media")


def subtitle_filename(bvid: str, lang: str) -> str:
    safe = "".join(ch for ch in lang if ch.isalnum() or ch in "-_") or "sub"
    return f"{bvid}.{safe}.srt"


def quote_url(url: str) -> str:
    return quote(url, safe=":/?&=%#[]@!$'()*+,;~")
