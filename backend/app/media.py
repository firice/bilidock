from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse

from .bili.client import BiliClient
from .config import Settings
from .media_token import ALLOWED_MEDIA_HOSTS, BILIBILI_MEDIA_HOSTS, decode, verify
from .url_security import UnsafeUrl

router = APIRouter(tags=["media"])

_M3U8_URI_RE = re.compile(r'URI="([^"]+)"')
_M3U8_ATTR_RE = re.compile(r"(#EXT-X-(?:MAP|KEY|MEDIA|PART|PRELOAD-HINT)[^\n]*)")
_CONTENT_RANGE_RE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$")
_MEDIA_STREAM_RETRIES = 128


def _content_range_bounds(value: str | None) -> tuple[int, int | None] | None:
    match = _CONTENT_RANGE_RE.fullmatch(str(value or "").strip())
    if not match:
        return None
    end = None if match.group(3) == "*" else int(match.group(3)) - 1
    return int(match.group(1)), end


def _client(request: Request) -> BiliClient:
    return request.app.state.bili


def _settings(request: Request) -> Settings:
    return request.app.state.settings


async def _open_media(
    client: BiliClient,
    url: str,
    *,
    range_header: str | None = None,
    max_redirects: int | None = None,
    allowed_hosts: tuple[str, ...] | None = ALLOWED_MEDIA_HOSTS,
) -> httpx.Response:
    """Fetch media with each redirect independently resolved and IP-pinned."""

    current = url
    if max_redirects is None:
        max_redirects = getattr(client.settings, "media_proxy_max_redirects", 3)
    max_redirects = max(0, min(int(max_redirects), 10))
    visited: set[str] = set()
    redirects = 0
    while True:
        canonical = urlparse(current)._replace(fragment="").geturl()
        if canonical in visited:
            raise UnsafeUrl("上游重定向检测到循环")
        visited.add(canonical)
        response = await client.open_media_pinned(current, range_header, allowed_hosts=allowed_hosts)
        if response.status_code not in {301, 302, 303, 307, 308}:
            return response
        location = response.headers.get("location")
        await response.aclose()
        if not location:
            raise UnsafeUrl("上游重定向缺少目标")
        redirects += 1
        if redirects > max_redirects:
            raise UnsafeUrl("上游重定向次数过多")
        current = urljoin(current, location)


def _validate(url: str, sig: str, secret: str, allowed_hosts: tuple[str, ...] | None) -> None:
    if not verify(secret, url, sig):
        raise HTTPException(status_code=403, detail={"code": "bad_signature", "message": "媒体链接签名无效"})
    from .url_security import split_safe_url

    try:
        split_safe_url(url, allowed_hosts=allowed_hosts)
    except UnsafeUrl:
        raise HTTPException(status_code=400, detail={"code": "bad_host", "message": "不支持代理该域名"})


async def _media_proxy(
    request: Request,
    u: str,
    sig: str,
    allowed_hosts: tuple[str, ...],
    *,
    normalize_bilibili_mime: bool = False,
):
    settings = _settings(request)
    try:
        url = decode(u)
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "bad_token", "message": "媒体链接无效"}) from None
    _validate(url, sig, settings.secret_key, allowed_hosts)
    client = _client(request)
    range_header = request.headers.get("range")
    try:
        upstream = await _open_media(
            client,
            url,
            range_header=range_header,
            max_redirects=settings.media_proxy_max_redirects,
            allowed_hosts=allowed_hosts,
        )
    except UnsafeUrl as exc:
        raise HTTPException(status_code=400, detail={"code": "bad_host", "message": str(exc)}) from exc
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

    raw_iterator = upstream.aiter_raw(65536)
    try:
        first_chunk = await anext(raw_iterator, b"")
    except httpx.HTTPError as exc:
        await upstream.aclose()
        raise HTTPException(
            status_code=502, detail={"code": "upstream", "message": f"上游媒体请求失败: {exc}"}
        ) from exc
    content_type = str(headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    bounds = _content_range_bounds(headers.get("content-range"))
    stream_start = bounds[0] if bounds else 0
    stream_end = bounds[1] if bounds else None
    if stream_end is None and headers.get("content-length"):
        try:
            stream_end = stream_start + int(headers["content-length"]) - 1
        except ValueError:
            stream_end = None
    if (
        normalize_bilibili_mime
        and content_type in {"application/json", "text/json"}
        and len(first_chunk) >= 8
        and first_chunk[4:8] == b"ftyp"
    ):
        headers["content-type"] = "video/mp4"

    async def stream():
        nonlocal upstream
        current_iterator = raw_iterator
        offset = stream_start
        retries = 0
        try:
            if first_chunk:
                yield first_chunk
                offset += len(first_chunk)
            while True:
                try:
                    async for chunk in current_iterator:
                        offset += len(chunk)
                        yield chunk
                except httpx.HTTPError:
                    if stream_end is None or offset > stream_end or retries >= _MEDIA_STREAM_RETRIES:
                        raise
                if stream_end is None or offset > stream_end:
                    return
                if retries >= _MEDIA_STREAM_RETRIES:
                    raise RuntimeError("上游媒体响应在续传重试后仍不完整")
                retries += 1
                await upstream.aclose()
                resume_range = f"bytes={offset}-{stream_end}"
                upstream = await _open_media(
                    client,
                    url,
                    range_header=resume_range,
                    max_redirects=settings.media_proxy_max_redirects,
                    allowed_hosts=allowed_hosts,
                )
                if upstream.status_code not in (200, 206):
                    await upstream.aclose()
                    raise RuntimeError(f"上游媒体续传返回 {upstream.status_code}")
                resumed = _content_range_bounds(upstream.headers.get("content-range"))
                if upstream.status_code != 206 or not resumed or resumed[0] != offset:
                    await upstream.aclose()
                    raise RuntimeError("上游媒体续传偏移不一致")
                current_iterator = upstream.aiter_raw(65536)
        finally:
            await upstream.aclose()

    return StreamingResponse(
        stream(), status_code=upstream.status_code, headers=headers, media_type=headers.get("content-type")
    )


async def media_proxy(request: Request, u: str = Query(...), sig: str = Query(...)):
    return await _media_proxy(request, u, sig, ALLOWED_MEDIA_HOSTS)


async def bilibili_media_proxy(request: Request, u: str = Query(...), sig: str = Query(...)):
    return await _media_proxy(
        request,
        u,
        sig,
        BILIBILI_MEDIA_HOSTS,
        normalize_bilibili_mime=True,
    )


router.add_api_route("/media", media_proxy, methods=["GET"], name="media_proxy")
router.add_api_route("/media", media_proxy, methods=["HEAD"], name="media_proxy_head", include_in_schema=False)
router.add_api_route("/media/bili", bilibili_media_proxy, methods=["GET"], name="bilibili_media_proxy")
router.add_api_route(
    "/media/bili", bilibili_media_proxy, methods=["HEAD"], name="bilibili_media_proxy_head", include_in_schema=False
)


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
    _validate(url, sig, settings.secret_key, ALLOWED_MEDIA_HOSTS)
    client = _client(request)
    upstream = None
    try:
        upstream = await _open_media(client, url, max_redirects=settings.media_proxy_max_redirects)
        raw = await upstream.aread()
        status = upstream.status_code
        base = str(upstream.url)
    except UnsafeUrl as exc:
        raise HTTPException(status_code=400, detail={"code": "bad_host", "message": str(exc)}) from exc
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
async def image_proxy(request: Request, u: str = Query(...), sig: str = Query(...)):
    settings = _settings(request)
    try:
        url = decode(u)
    except ValueError:
        raise HTTPException(status_code=400, detail={"code": "bad_token", "message": "图片链接无效"}) from None
    _validate(url, sig, settings.secret_key, ALLOWED_MEDIA_HOSTS)
    client = _client(request)
    try:
        resp = await _open_media(client, url, max_redirects=settings.media_proxy_max_redirects)
    except UnsafeUrl as exc:
        raise HTTPException(status_code=400, detail={"code": "bad_host", "message": str(exc)}) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail={"code": "upstream", "message": str(exc)}) from exc
    if resp.status_code != 200:
        await resp.aclose()
        raise HTTPException(status_code=resp.status_code, detail={"code": "upstream", "message": "图片获取失败"})
    content_type = resp.headers.get("content-type", "").split(";", 1)[0].lower()
    if not content_type.startswith("image/") or content_type == "image/svg+xml":
        await resp.aclose()
        raise HTTPException(status_code=415, detail={"code": "bad_content_type", "message": "上游不是安全的图片类型"})
    try:
        content = await resp.aread()
    finally:
        await resp.aclose()
    return Response(content=content, media_type=content_type, headers={"cache-control": "public, max-age=86400"})
