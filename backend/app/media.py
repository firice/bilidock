from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse

from .bili.client import BiliClient
from .config import Settings
from .media_token import decode, is_allowed, verify

router = APIRouter(tags=["media"])

_M3U8_URI_RE = re.compile(r'URI="([^"]+)"')
_M3U8_ATTR_RE = re.compile(r"(#EXT-X-(?:MAP|KEY|MEDIA|PART|PRELOAD-HINT)[^\n]*)")


def _client(request: Request) -> BiliClient:
    return request.app.state.bili


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _validate(url: str, sig: str, secret: str) -> None:
    if not verify(secret, url, sig):
        raise HTTPException(status_code=403, detail={"code": "bad_signature", "message": "媒体链接签名无效"})
    if not is_allowed(url):
        raise HTTPException(status_code=400, detail={"code": "bad_host", "message": "不支持代理该域名"})


async def media_proxy(request: Request, u: str = Query(...), sig: str = Query(...)):
    settings = _settings(request)
    try:
        url = decode(u)
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "bad_token", "message": "媒体链接无效"}) from None
    _validate(url, sig, settings.secret_key)
    client = _client(request)
    range_header = request.headers.get("range")
    try:
        upstream = await client.open_media(url, range_header)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail={"code": "upstream", "message": f"上游媒体请求失败: {exc}"}
        ) from exc
    if upstream.status_code not in (200, 206):
        await upstream.aclose()
        raise HTTPException(
            status_code=upstream.status_code if upstream.status_code < 500 else 502,
            detail={"code": "upstream", "message": f"媒体服务器返回 {upstream.status_code}"},
        )
    headers = {}
    for key in ("content-type", "content-length", "content-range", "accept-ranges", "etag", "last-modified"):
        value = upstream.headers.get(key)
        if value:
            headers[key] = value
    headers.setdefault("accept-ranges", "bytes")
    headers["cache-control"] = "private, max-age=1800"
    if request.method == "HEAD":
        await upstream.aclose()
        return Response(status_code=upstream.status_code, headers=headers)

    async def stream():
        try:
            async for chunk in upstream.aiter_raw(65536):
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(
        stream(), status_code=upstream.status_code, headers=headers, media_type=headers.get("content-type")
    )


router.add_api_route("/media", media_proxy, methods=["GET"], name="media_proxy")
router.add_api_route("/media", media_proxy, methods=["HEAD"], name="media_proxy_head", include_in_schema=False)


def _looks_like_playlist(url: str) -> bool:
    path = urlparse(url).path.lower()
    return path.endswith(".m3u8") or path.endswith(".m3u")


@router.get("/media/hls")
async def hls_proxy(request: Request, u: str = Query(...), sig: str = Query(...)):
    settings = _settings(request)
    try:
        url = decode(u)
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "bad_token", "message": "播放列表链接无效"}) from None
    _validate(url, sig, settings.secret_key)
    client = _client(request)
    upstream = None
    try:
        upstream = await client.open_media(url)
        raw = await upstream.aread()
        status = upstream.status_code
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502, detail={"code": "upstream", "message": f"上游播放列表请求失败: {exc}"}
        ) from exc
    finally:
        try:
            await upstream.aclose()
        except Exception:
            pass
    if status not in (200, 206):
        raise HTTPException(status_code=status, detail={"code": "upstream", "message": f"播放列表返回 {status}"})
    text = raw.decode("utf-8", errors="replace")
    base = str(upstream.url)
    secret = settings.secret_key

    def proxy(target: str) -> str:
        from .media_token import proxied

        absolute = urljoin(base, target)

        endpoint = "/media/hls" if _looks_like_playlist(absolute) else "/media"
        return proxied(absolute, secret, endpoint=endpoint)

    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            lines.append("")
            continue
        if stripped.startswith("#"):

            def repl(match: re.Match[str]) -> str:
                return f'URI="{proxy(match.group(1))}"'

            lines.append(_M3U8_URI_RE.sub(repl, line))
        else:
            lines.append(proxy(stripped))
    return Response("\n".join(lines), media_type="application/vnd.apple.mpegurl", headers={"cache-control": "no-store"})


@router.get("/img")
async def image_proxy(request: Request, u: str = Query(...)):
    _settings(request)
    try:
        url = decode(u)
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "bad_token", "message": "图片链接无效"}) from None
    if not is_allowed(url):
        raise HTTPException(status_code=400, detail={"code": "bad_host", "message": "不支持代理该图片域名"})
    client = _client(request)
    try:
        resp = await client._http.get(
            url,
            headers={"User-Agent": client.settings.user_agent, "Referer": "https://www.bilibili.com/"},
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail={"code": "upstream", "message": str(exc)}) from exc
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail={"code": "upstream", "message": "图片获取失败"})
    return Response(
        content=resp.content,
        media_type=resp.headers.get("content-type", "image/jpeg"),
        headers={"cache-control": "public, max-age=86400"},
    )
