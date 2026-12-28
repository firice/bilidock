from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from subprocess import TimeoutExpired
from typing import Any
from urllib.parse import urljoin

import httpx

from .asr import formats as asr_formats
from .bili import video as video_service
from .bili.client import BiliClient, _pinned_client
from .cast import CastService
from .config import Settings
from .jobs import JobCancelled, JobContext, JobManager
from .media_token import ALLOWED_MEDIA_HOSTS
from .resumable import ResumeMetadata, discard_metadata, flush_metadata, load_metadata, reset_part, sidecar_path
from .store import Store
from .url_security import resolve_public_host

_SAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


MAX_FILENAME_BYTES = 255
MAX_TITLE_BYTES = 200
_MAX_EXTERNAL_BYTES = 4 * 1024 * 1024 * 1024
_MAX_EXTERNAL_REDIRECTS = 3
_EXTERNAL_CHUNK_SIZE = 262144

# Range downloads are intentionally reserved for larger known-size streams.
# Small files keep the old single-connection path, which avoids extra requests
# and preserves behaviour for servers with incomplete Range implementations.
RESUMABLE_MIN_SIZE = 8 * 1024 * 1024
RESUMABLE_CHUNK_SIZE = 4 * 1024 * 1024
RESUMABLE_MAX_CONCURRENCY = 4
RESUMABLE_MAX_RETRIES = 2
RESUMABLE_FREE_MARGIN = 8 * 1024 * 1024
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_FFMPEG_RECONNECT_ARGS = [
    "-reconnect",
    "1",
    "-reconnect_streamed",
    "1",
    "-reconnect_on_network_error",
    "1",
    "-reconnect_on_http_error",
    "408,429,500,502,503,504",
    "-reconnect_delay_max",
    "5",
    "-rw_timeout",
    "30000000",
    "-seekable",
    "0",
]


_FORMATTERS = {
    "srt": asr_formats.to_srt,
    "vtt": asr_formats.to_vtt,
    "ass": asr_formats.to_ass,
    "txt": asr_formats.to_txt,
}


def truncate_utf8(text: str, limit: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", "ignore")


def limit_filename(filename: str, limit: int = MAX_FILENAME_BYTES) -> str:
    if len(filename.encode("utf-8")) <= limit:
        return filename
    stem, dot, ext = filename.rpartition(".")
    if not dot or not ext:
        return truncate_utf8(filename, limit)
    suffix = f".{ext}"
    budget = max(1, limit - len(suffix.encode("utf-8")))
    return truncate_utf8(stem, budget) + suffix


def safe_filename(name: str, fallback: str = "bilibili") -> str:
    name = _SAFE.sub("_", (name or "").strip())
    name = re.sub(r"\s+", " ", name).strip(" .")
    text = truncate_utf8(name or fallback, MAX_TITLE_BYTES).strip(" .")
    return (text or fallback)[:120]


def safe_bvid(bvid: str) -> str:
    return safe_filename(bvid, "video")


def _ffmpeg_input_args(url: str, headers: str) -> list[str]:
    return [*_FFMPEG_RECONNECT_ARGS, "-headers", headers, "-i", url]


def _stream_candidates(stream: dict[str, Any] | None) -> list[str]:
    if not stream:
        return []
    urls = [stream.get("rawUrl"), *(stream.get("rawBackupUrls") or [])]
    return list(dict.fromkeys(str(url).strip() for url in urls if str(url or "").strip()))


def _resumable_stream_key(bvid: str, cid: int, qn: int, stream: dict[str, Any]) -> str:
    """Return a stable identity that excludes expiring signed URL queries."""

    identity = f"mixed:{bvid}:{int(cid)}:{int(qn)}:{stream.get('quality') or qn}:{stream.get('format') or 'mp4'}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def _external_headers(headers: dict[str, str] | None) -> dict[str, str]:
    """Keep media request headers free of browser credentials and origin data."""

    return {
        str(key): str(value)
        for key, value in (headers or {}).items()
        if str(key).casefold() not in {"cookie", "origin"}
    }


async def _download_external_file(
    url: str,
    destination: Path,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 60.0,
    max_bytes: int = _MAX_EXTERNAL_BYTES,
    max_redirects: int = _MAX_EXTERNAL_REDIRECTS,
    on_progress: Callable[[int], None] | None = None,
) -> int:
    """Stream an allow-listed media URL without forwarding browser credentials.

    Redirects are handled one at a time so that every target is validated before
    it is requested.  Responses are closed before moving to the next hop and the
    byte limit applies both to the announced and actual response size.
    """

    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")
    if max_redirects < 0:
        raise ValueError("max_redirects must be non-negative")
    max_bytes = min(int(max_bytes), _MAX_EXTERNAL_BYTES)
    max_redirects = min(int(max_redirects), _MAX_EXTERNAL_REDIRECTS)
    request_headers = _external_headers(headers)
    current = str(url).strip()
    redirects = 0
    destination_touched = False
    request_timeout = max(0.1, min(float(timeout), 900.0))

    try:
        while True:
            # Resolve and pin each hop immediately before connecting. A regular
            # client after validation would perform a second DNS lookup and leave
            # a DNS-rebinding window between the safety check and the request.
            parts, ip = await resolve_public_host(current, allowed_hosts=ALLOWED_MEDIA_HOSTS)
            client = _pinned_client(parts, ip, request_timeout)
            response: httpx.Response | None = None
            try:
                request = client.build_request("GET", current, headers=request_headers)
                # build_request may merge a client's cookie jar. Remove these
                # headers again so this helper never sends Cookie or Origin.
                for key in list(request.headers):
                    if key.casefold() in {"cookie", "origin"}:
                        del request.headers[key]
                response = await client.send(request, stream=True)
                status = response.status_code
                if status in _REDIRECT_STATUS_CODES:
                    location = response.headers.get("location")
                    if not location:
                        raise RuntimeError("直链服务器重定向缺少目标")
                    redirects += 1
                    if redirects > max_redirects:
                        raise RuntimeError("直链服务器重定向次数过多")
                    current = urljoin(current, location)
                    continue
                if status < 200 or status >= 300:
                    raise RuntimeError(f"直链下载失败（HTTP {status}）")
                announced = response.headers.get("content-length")
                if announced:
                    try:
                        announced_size = int(announced)
                    except ValueError as exc:
                        raise RuntimeError("直链服务器返回了无效大小") from exc
                    if announced_size < 0 or announced_size > max_bytes:
                        raise RuntimeError("直链下载超过大小限制")
                total = 0
                with destination.open("wb") as handle:
                    destination_touched = True
                    async for chunk in response.aiter_bytes(_EXTERNAL_CHUNK_SIZE):
                        total += len(chunk)
                        if total > max_bytes:
                            raise RuntimeError("直链下载超过大小限制")
                        handle.write(chunk)
                        if on_progress is not None:
                            on_progress(total)
                return total
            finally:
                try:
                    if response is not None:
                        await response.aclose()
                finally:
                    await client.aclose()
    except Exception:
        if destination_touched:
            destination.unlink(missing_ok=True)
        raise


class _RangeUnsupported(RuntimeError):
    """The origin ignored a Range request and returned a complete response."""


async def _open_external_response(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: float = 60.0,
    max_redirects: int = _MAX_EXTERNAL_REDIRECTS,
) -> tuple[httpx.AsyncClient, httpx.Response]:
    """Open one validated media response, following only safe redirects."""

    current = str(url).strip()
    redirects = 0
    request_headers = _external_headers(headers)
    request_headers.update({str(key): str(value) for key, value in (extra_headers or {}).items()})
    request_timeout = max(0.1, min(float(timeout), 900.0))
    while True:
        parts, ip = await resolve_public_host(current, allowed_hosts=ALLOWED_MEDIA_HOSTS)
        client = _pinned_client(parts, ip, request_timeout)
        response: httpx.Response | None = None
        try:
            request = client.build_request("GET", current, headers=request_headers)
            # A caller or client cookie jar must never add browser credentials to
            # a media request.  Keep this defence in the Range path as well.
            for key in list(request.headers):
                if key.casefold() in {"cookie", "origin"}:
                    del request.headers[key]
            response = await client.send(request, stream=True)
            status = response.status_code
            if status in _REDIRECT_STATUS_CODES:
                location = response.headers.get("location")
                if not location:
                    raise RuntimeError("直链服务器重定向缺少目标")
                redirects += 1
                if redirects > max_redirects:
                    raise RuntimeError("直链服务器重定向次数过多")
                await response.aclose()
                await client.aclose()
                current = urljoin(current, location)
                continue
            return client, response
        except Exception:
            try:
                if response is not None:
                    await response.aclose()
            finally:
                await client.aclose()
            raise


def _content_range(
    value: str | None,
    *,
    start: int,
    end: int,
    total_size: int,
) -> int:
    match = re.fullmatch(r"\s*bytes\s+(\d+)-(\d+)/(\d+|\*)\s*", str(value or ""), re.IGNORECASE)
    if match is None:
        raise RuntimeError("Range 响应缺少有效 Content-Range")
    actual_start, actual_end = int(match.group(1)), int(match.group(2))
    actual_total = match.group(3)
    if actual_start != start or actual_end != end:
        raise RuntimeError("Range 响应的 Content-Range 与请求不一致")
    if actual_total == "*" or int(actual_total) != total_size:
        raise RuntimeError("Range 响应的总大小与播放地址不一致")
    return actual_end - actual_start + 1


async def _download_range_chunk(
    url: str,
    part: Path,
    *,
    start: int,
    end: int,
    total_size: int,
    headers: dict[str, str],
    max_redirects: int,
) -> bool:
    """Fetch one exact byte range and write it at its absolute offset.

    ``False`` means the origin returned 200 and ignored Range.  The caller then
    discards the partial state and safely falls back to a single connection.
    """

    client, response = await _open_external_response(
        url,
        headers=headers,
        extra_headers={"Range": f"bytes={start}-{end}"},
        max_redirects=max_redirects,
    )
    try:
        status = int(response.status_code)
        if status == 200:
            return False
        if status != 206:
            raise RuntimeError(f"直链 Range 下载失败（HTTP {status}）")
        expected = _content_range(
            response.headers.get("content-range"),
            start=start,
            end=end,
            total_size=total_size,
        )
        announced = response.headers.get("content-length")
        if announced:
            try:
                if int(announced) != expected:
                    raise RuntimeError("Range 响应的 Content-Length 与请求不一致")
            except ValueError as exc:
                raise RuntimeError("Range 响应返回了无效 Content-Length") from exc
        received = 0
        with part.open("r+b") as handle:
            handle.seek(start)
            async for chunk in response.aiter_bytes(_EXTERNAL_CHUNK_SIZE):
                received += len(chunk)
                if received > expected:
                    raise RuntimeError("Range 响应超过请求的块大小")
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if received != expected:
            raise RuntimeError("Range 响应提前结束")
        return True
    finally:
        try:
            await response.aclose()
        finally:
            await client.aclose()


async def _download_external_resumable(
    url: str,
    part: Path,
    *,
    stream_key: str,
    total_size: int,
    headers: dict[str, str] | None = None,
    max_bytes: int = _MAX_EXTERNAL_BYTES,
    max_redirects: int = _MAX_EXTERNAL_REDIRECTS,
    chunk_size: int = RESUMABLE_CHUNK_SIZE,
    max_concurrency: int = RESUMABLE_MAX_CONCURRENCY,
    max_retries: int = RESUMABLE_MAX_RETRIES,
    on_progress: Callable[[int], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> int:
    """Download a known-size direct stream with crash-safe Range resumption."""

    total_size = int(total_size)
    chunk_size = max(1, int(chunk_size))
    max_concurrency = max(1, min(int(max_concurrency), 8))
    max_retries = max(0, min(int(max_retries), 4))
    if total_size <= 0:
        raise ValueError("resumable download requires a positive total size")
    if total_size > min(int(max_bytes), _MAX_EXTERNAL_BYTES):
        raise RuntimeError("直链下载超过大小限制")

    part = Path(part)
    metadata = sidecar_path(part)
    part.parent.mkdir(parents=True, exist_ok=True)
    state = load_metadata(metadata, stream_key=stream_key, total_size=total_size, chunk_size=chunk_size)
    try:
        part_size = part.stat().st_size
    except OSError:
        part_size = 0
    if state is None or part_size > total_size:
        reset_part(part, metadata)
        part_size = 0
        state = ResumeMetadata(str(stream_key), total_size, chunk_size)
    elif part_size != total_size:
        # A previously preallocated file was truncated.  The byte offsets are
        # no longer trustworthy, so retain the stream identity but restart its
        # block list.
        state.completed_chunks.clear()

    try:
        try:
            free = shutil.disk_usage(part.parent).free
        except OSError:
            free = total_size + RESUMABLE_FREE_MARGIN
        needed = max(0, total_size - part_size)
        if free < needed + RESUMABLE_FREE_MARGIN:
            raise RuntimeError("磁盘空间不足，无法安全继续直链下载")
        with part.open("ab") as handle:
            handle.truncate(total_size)
        flush_metadata(metadata, state)

        lock = asyncio.Lock()

        def completed_bytes() -> int:
            return sum(
                min(chunk_size, total_size - index * chunk_size)
                for index in state.completed_chunks
                if index >= 0 and index * chunk_size < total_size
            )

        def check() -> None:
            if check_cancelled is not None:
                check_cancelled()

        check()
        if on_progress is not None:
            on_progress(completed_bytes())

        chunk_count = state.chunk_count
        missing = [index for index in range(chunk_count) if index not in state.completed_chunks]
        if not missing:
            if part.stat().st_size != total_size:
                raise RuntimeError("断点文件大小不完整")
            return total_size

        async def fetch(index: int) -> bool:
            start = index * chunk_size
            end = min(total_size - 1, start + chunk_size - 1)
            for attempt in range(max_retries + 1):
                check()
                try:
                    supported = await _download_range_chunk(
                        url,
                        part,
                        start=start,
                        end=end,
                        total_size=total_size,
                        headers=headers or {},
                        max_redirects=max_redirects,
                    )
                    if not supported:
                        raise _RangeUnsupported()
                    return True
                except _RangeUnsupported:
                    raise
                except Exception:
                    check()
                    if attempt >= max_retries:
                        raise
                    await asyncio.sleep(min(0.25 * (2**attempt), 1.0))
            return False

        async def mark_complete(index: int) -> None:
            async with lock:
                state.completed_chunks.add(index)
                flush_metadata(metadata, state)
                done = completed_bytes()
            if on_progress is not None:
                on_progress(done)

        # Probe one block first.  This prevents a server that ignores Range
        # from receiving several full-body requests before fallback is chosen.
        try:
            await fetch(missing[0])
        except _RangeUnsupported:
            reset_part(part, metadata)
            actual = await _download_external_file(
                url,
                part,
                headers=headers,
                max_bytes=max_bytes,
                max_redirects=max_redirects,
                on_progress=on_progress,
            )
            if actual != total_size:
                part.unlink(missing_ok=True)
                raise RuntimeError("直链响应提前结束")
            discard_metadata(metadata)
            return actual
        await mark_complete(missing[0])

        remaining = missing[1:]
        if remaining:
            semaphore = asyncio.Semaphore(max_concurrency)

            async def worker(index: int) -> None:
                async with semaphore:
                    await fetch(index)
                    await mark_complete(index)

            tasks = [asyncio.create_task(worker(index)) for index in remaining]
            try:
                await asyncio.gather(*tasks)
            except BaseException:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                raise
        if len(state.completed_chunks) != chunk_count or part.stat().st_size != total_size:
            raise RuntimeError("Range 下载没有完成全部块")
        flush_metadata(metadata, state)
        return total_size
    except BaseException:
        # This runs for network failure and JobCancelled alike.  The caller can
        # refresh the signed URL and invoke us again with the same stream key.
        flush_metadata(metadata, state)
        raise


def _stream_output_args(mode: str, merge_audio: bool) -> list[str]:
    if merge_audio:
        return ["-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart"]
    if mode == "audio":
        return ["-vn", "-c:a", "copy"]
    if mode == "vonly":
        return ["-map", "0:v:0", "-an", "-c:v", "copy", "-movflags", "+faststart"]
    return ["-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", "-movflags", "+faststart"]


class Downloads:
    def __init__(
        self,
        settings: Settings,
        client: BiliClient,
        store: Store,
        jobs: JobManager,
        cast_provider: Callable[[], CastService] | None = None,
    ):
        self.settings = settings
        self.client = client
        self.store = store
        self.jobs = jobs
        self.cast_provider = cast_provider
        Path(settings.download_dir).mkdir(parents=True, exist_ok=True)

    def start(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.jobs.submit("download", payload, self._run)

    def _target_path(self, filename: str) -> Path:
        root = Path(self.settings.download_dir).resolve()
        out = Path(self.settings.download_dir) / limit_filename(filename)
        if out.resolve().parent != root:
            raise RuntimeError("文件名非法，已阻止写出下载目录")
        return out

    def _ffmpeg_headers(self) -> str:
        ua = self.settings.user_agent.replace("\r", " ").replace("\n", " ")
        return f"Referer: https://www.bilibili.com/\r\nUser-Agent: {ua}\r\n"

    def _valid_media_output(self, path: Path, *, require_video: bool, require_audio: bool) -> bool:
        try:
            if path.stat().st_size <= 1024:
                return False
        except OSError:
            return False
        if not hasattr(subprocess, "run"):
            return False
        try:
            probe = subprocess.run(
                [
                    self.settings.ffprobe_bin,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration:stream=codec_type,duration",
                    "-of",
                    "json",
                    str(path),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
        except FileNotFoundError, OSError, TimeoutExpired:
            return False
        if probe.returncode != 0:
            return False
        try:
            payload = json.loads(probe.stdout)
            streams = payload.get("streams") or []
            types = {str(item.get("codec_type") or "") for item in streams}
            durations = [
                float(item["duration"])
                for item in streams
                if str(item.get("duration") or "").replace(".", "", 1).isdigit()
            ]
            format_duration = float((payload.get("format") or {}).get("duration") or 0)
        except AttributeError, TypeError, ValueError, json.JSONDecodeError:
            return False
        return (
            (not require_video or "video" in types)
            and (not require_audio or "audio" in types)
            and max([format_duration, *durations], default=0) > 0
        )

    def _pick_streams(
        self, play: dict[str, Any], qn: int, audio_qn: int | None
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if not play.get("dash"):
            durls = [item for item in (play.get("durl") or []) if isinstance(item, dict)]
            durl = next((item for item in durls if _stream_candidates(item)), durls[0] if durls else {})
            quality = int(durl.get("quality") or play.get("quality") or qn)
            try:
                length_ms = float(durl.get("length") or 0)
            except TypeError, ValueError:
                length_ms = 0
            if not math.isfinite(length_ms) or length_ms < 0:
                length_ms = 0
            return {
                "rawUrl": durl.get("rawUrl"),
                "rawBackupUrls": list(durl.get("rawBackupUrls") or []),
                "url": durl.get("url"),
                "id": quality,
                "duration": length_ms / 1000 if length_ms > 0 else 0,
            }, None
        videos = play.get("qualities") or []
        if not videos:
            raise RuntimeError("没有可用的视频流")
        chosen = next((v for v in videos if int(v["id"]) == int(qn)), None)
        if chosen is None:
            chosen = next((v for v in videos if int(v["id"]) <= int(qn)), videos[-1])
        audios = play.get("audios") or []
        audio = None
        if audios:
            audio = next((a for a in audios if audio_qn and int(a["id"]) == int(audio_qn)), None) or audios[0]
        return chosen, audio

    async def _fetch_cid(self, bvid: str, page: int) -> int:
        from .bili.session import bili_session

        async with bili_session(self.settings, self.store) as client:
            pages = await video_service.get_pages(client, bvid)
        if not pages:
            return 0
        chosen = next((p for p in pages if int(p.get("page") or 0) == int(page)), pages[0])
        return int(chosen.get("cid") or 0)

    async def _fetch_playurl(self, bvid: str, cid: int, qn: int, bangumi: bool, ep_id: int = 0) -> dict[str, Any]:

        from .bili.session import bili_session

        async with bili_session(self.settings, self.store) as client:
            return await video_service.get_playurl(
                client, self.settings, bvid, cid, qn=qn, bangumi=bangumi, ep_id=ep_id
            )

    async def _fetch_detail(self, bvid: str) -> dict[str, Any]:
        from .bili.session import bili_session

        async with bili_session(self.settings, self.store) as client:
            return await video_service.get_detail(client, self.settings, bvid)

    async def _fetch_subtitles(self, bvid: str, cid: int, aid: int) -> list[dict[str, Any]]:
        from .bili.session import bili_session

        async with bili_session(self.settings, self.store) as client:
            return await video_service.get_subtitles(client, self.settings, self.store, bvid, cid, aid)

    async def _fetch_danmaku(self, cid: int) -> list[dict[str, Any]]:
        from .bili import danmaku as danmaku_service
        from .bili.session import bili_session

        async with bili_session(self.settings, self.store) as client:
            return await danmaku_service.get_danmaku(client, cid)

    def _run_mixed(
        self,
        ctx: JobContext,
        payload: dict[str, Any],
        bvid: str,
        cid: int,
        qn: int,
        title: str,
        page: int,
        bangumi: bool,
        ep_id: int = 0,
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                ctx.check()
                if attempt:
                    ctx.update(
                        stage="重新获取直链",
                        message=f"直链 CDN 失败，正在重试第 {attempt + 1} 次",
                    )
                    time.sleep(min(2**attempt, 4))
                return self._run_mixed_once(
                    ctx, payload, bvid, cid, qn, title, page, bangumi, ep_id, candidate_index=attempt
                )
            except JobCancelled:
                raise
            except Exception as exc:
                if ctx.cancelled.is_set():
                    raise JobCancelled() from exc
                last_error = exc
        raise RuntimeError(f"直链下载失败（重试 3 次）：{last_error}") from last_error

    def _run_mixed_once(
        self,
        ctx: JobContext,
        payload: dict[str, Any],
        bvid: str,
        cid: int,
        qn: int,
        title: str,
        page: int,
        bangumi: bool,
        ep_id: int = 0,
        candidate_index: int = 0,
    ) -> dict[str, Any]:

        ctx.update(stage="获取直链", progress=0.05)
        stream = asyncio.run(self._fetch_progressive(bvid, cid, qn, bangumi, ep_id))
        if not stream or not _stream_candidates(stream):
            raise RuntimeError("该视频没有免转码的直链（B 站只对部分清晰度提供）")
        suffix = "mp4"
        base = f"{safe_filename(title)}-{safe_bvid(bvid)}-direct"
        if page and page > 1:
            base += f"-P{page}"
        filename = f"{base}-{stream.get('quality') or qn}.{suffix}"
        out = self._target_path(filename)
        if out.exists() and self._valid_media_output(out, require_video=True, require_audio=True):
            return {
                "path": str(out),
                "filename": filename,
                "size": out.stat().st_size,
                "title": title,
                "bvid": bvid,
                "page": page,
                "quality": stream.get("quality"),
                "transcoded": False,
                "cached": True,
            }
        headers = {
            "Referer": "https://www.bilibili.com/",
            "User-Agent": self.settings.user_agent,
        }
        expected = int(stream.get("size") or 0)
        use_resumable = expected >= RESUMABLE_MIN_SIZE
        stream_key = _resumable_stream_key(bvid, cid, qn, stream) if use_resumable else ""
        out.unlink(missing_ok=True)
        tmp = (
            Path(self.settings.tmp_dir) / f"dl-resume-{stream_key}.mp4"
            if use_resumable
            else Path(self.settings.tmp_dir) / f"dl-{uuid.uuid4().hex[:8]}.mp4"
        )
        candidates = _stream_candidates(stream)
        if not candidates:
            raise RuntimeError("直链下载地址为空")
        raw_url = candidates[candidate_index % len(candidates)]
        last_progress_at = 0.0
        last_progress_bytes = 0
        progress_started = time.monotonic()

        async def grab() -> None:
            def progress(done: int) -> None:
                nonlocal last_progress_at, last_progress_bytes
                ctx.check()
                now = time.monotonic()
                if expected and (now - last_progress_at >= 1.0 or done >= expected):
                    elapsed = max(0.1, now - progress_started)
                    speed = done / elapsed / 1048576
                    last_progress_at = now
                    last_progress_bytes = done
                    ctx.update(
                        stage="下载中",
                        progress=min(0.97, 0.06 + 0.9 * done / expected),
                        message=f"{done // 1048576}MB / {expected // 1048576}MB · {speed:.1f}MB/s",
                    )
                elif not expected and (now - last_progress_at >= 1.0 or done - last_progress_bytes >= 8 * 1048576):
                    elapsed = max(0.1, now - progress_started)
                    speed = done / elapsed / 1048576
                    last_progress_at = now
                    last_progress_bytes = done
                    ctx.update(stage="下载中", message=f"已接收 {done // 1048576}MB · {speed:.1f}MB/s")

            if use_resumable:
                await _download_external_resumable(
                    raw_url,
                    tmp,
                    stream_key=stream_key,
                    total_size=expected,
                    headers=headers,
                    max_redirects=self.settings.media_proxy_max_redirects,
                    on_progress=progress,
                    check_cancelled=ctx.check,
                )
            else:
                await _download_external_file(
                    raw_url,
                    tmp,
                    headers=headers,
                    max_redirects=self.settings.media_proxy_max_redirects,
                    on_progress=progress,
                )

        try:
            asyncio.run(grab())
        except JobCancelled:
            if not use_resumable:
                tmp.unlink(missing_ok=True)
            raise
        except Exception as exc:
            if not use_resumable:
                tmp.unlink(missing_ok=True)
            if ctx.cancelled.is_set():
                raise JobCancelled() from exc
            raise RuntimeError(f"直链下载失败：{exc}") from exc
        if ctx.cancelled.is_set():
            if not use_resumable:
                tmp.unlink(missing_ok=True)
            raise JobCancelled()
        if not tmp.exists() or not self._valid_media_output(tmp, require_video=True, require_audio=True):
            tmp.unlink(missing_ok=True)
            if use_resumable:
                discard_metadata(sidecar_path(tmp))
            raise RuntimeError("直链下载失败：文件没有可用的视频轨道")
        ctx.check()
        try:
            shutil.move(str(tmp), str(out))
        except Exception as exc:
            if not use_resumable:
                tmp.unlink(missing_ok=True)
            if ctx.cancelled.is_set():
                raise JobCancelled() from exc
            raise RuntimeError(f"直链文件写入失败：{exc}") from exc
        if use_resumable:
            discard_metadata(sidecar_path(tmp))
        ctx.update(stage="完成", progress=0.99)
        return {
            "path": str(out),
            "filename": filename,
            "size": out.stat().st_size,
            "title": title,
            "bvid": bvid,
            "page": page,
            "quality": stream.get("quality"),
            "transcoded": False,
        }

    async def _fetch_progressive(
        self, bvid: str, cid: int, qn: int, bangumi: bool, ep_id: int = 0
    ) -> dict[str, Any] | None:
        from .bili.session import bili_session

        async with bili_session(self.settings, self.store) as client:
            return await video_service.get_progressive(client, self.settings, bvid, cid, qn=qn, ep_id=ep_id)

    def _run_hls(
        self,
        ctx: JobContext,
        payload: dict[str, Any],
        bvid: str,
        cid: int,
        qn: int,
        title: str,
        page: int,
        ep_id: int = 0,
        bangumi: bool = False,
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                ctx.check()
                if attempt:
                    ctx.update(
                        stage="重新获取投屏地址",
                        progress=0.04,
                        message=f"投屏 HLS 失败，正在重试第 {attempt + 1} 次",
                    )
                    time.sleep(min(2**attempt, 4))
                return self._run_hls_once(ctx, payload, bvid, cid, qn, title, page, ep_id, bangumi)
            except Exception as exc:
                if ctx.cancelled.is_set():
                    raise
                last_error = exc
        raise RuntimeError(f"投屏 HLS 失败（重试 3 次）：{last_error}") from last_error

    def _run_hls_once(
        self,
        ctx: JobContext,
        payload: dict[str, Any],
        bvid: str,
        cid: int,
        qn: int,
        title: str,
        page: int,
        ep_id: int = 0,
        bangumi: bool = False,
    ) -> dict[str, Any]:

        provider = self.cast_provider
        if provider is None:
            raise RuntimeError("投屏 HLS 下载不可用：服务端还没有接入投屏服务")
        try:
            cast = provider()
        except Exception as exc:
            raise RuntimeError(f"投屏服务不可用：{exc}") from exc
        if cast is None:
            raise RuntimeError("投屏 HLS 下载不可用：服务端还没有接入投屏服务")

        base = f"{safe_filename(title)}-{safe_bvid(bvid)}-hls"
        if page and page > 1:
            base += f"-P{page}"
        cached = self._cached_hls(base, qn, title, bvid, page)
        if cached:
            ctx.update(stage="完成", progress=0.99)
            return cached

        ctx.update(stage="准备投屏通道", progress=0.04, message="正在通过投屏通道获取音画一体流")
        try:
            session = asyncio.run(
                self._hls_capture(ctx, cast, bvid, cid, qn, uuid.uuid4().hex[:8], ep_id=ep_id, bangumi=bangumi)
            )
        except JobCancelled:
            raise
        except Exception as exc:
            if not bangumi or not ep_id:
                raise RuntimeError(f"投屏封装失败：{exc}") from exc
            preview = asyncio.run(self._fetch_progressive(bvid, cid, qn, True, ep_id))
            if not preview or not _stream_candidates(preview):
                raise RuntimeError(f"番剧投屏失败，且当前账号没有可用预览直链：{exc}") from exc
            result = self._run_mixed(ctx, payload, bvid, cid, qn, title, page, True, ep_id)
            result["preview"] = bool(preview.get("isPreview", True))
            result["qualityLabel"] = "会员预览片段" if result["preview"] else preview.get("desc", "")
            result["fallback"] = "pgc-preview-direct"
            return result
        workdir = Path(session["dir"])
        quality = int(session.get("qn") or qn)
        label = str(session.get("label") or "")
        duration = int(session.get("duration") or 0)
        filename = f"{base}-{quality}.mp4"
        out = self._target_path(filename)
        try:
            if out.exists() and self._valid_media_output(out, require_video=True, require_audio=True):
                return {
                    "path": str(out),
                    "filename": filename,
                    "size": out.stat().st_size,
                    "title": title,
                    "bvid": bvid,
                    "page": page,
                    "quality": quality,
                    "qualityLabel": label,
                    "transcoded": False,
                    "cached": True,
                    "url": None,
                }
            playlist = workdir / "index.m3u8"
            if not playlist.exists():
                raise RuntimeError("投屏封装没有生成 m3u8")
            local = self._local_playlist(playlist)
            size = self._remux(ctx, local, out, duration)
        finally:
            self._drop_session(session)
        ctx.update(stage="完成", progress=0.99)
        return {
            "path": str(out),
            "filename": filename,
            "size": size,
            "title": title,
            "bvid": bvid,
            "page": page,
            "quality": quality,
            "qualityLabel": label,
            "transcoded": False,
            "cached": False,
            "url": None,
        }

    async def _hls_capture(
        self,
        ctx: JobContext,
        cast: CastService,
        bvid: str,
        cid: int,
        qn: int,
        tag: str,
        ep_id: int = 0,
        bangumi: bool = False,
    ) -> dict[str, Any]:
        from .bili.session import bili_session

        async with bili_session(self.settings, self.store) as client:
            try:
                service = cast.isolated(client, tag)
            except AttributeError as exc:
                raise RuntimeError("投屏服务不兼容：缺少 isolated() 方法") from exc
            session = await service.ensure(bvid, cid, qn, ep_id=ep_id, bangumi=bangumi)
            try:
                await self._hls_wait(ctx, session)
            except Exception:
                self._drop_session(session)
                raise
            return session

    def _cached_hls(self, base: str, qn: int, title: str, bvid: str, page: int) -> dict[str, Any] | None:
        out = self._target_path(f"{base}-{qn}.mp4")
        try:
            size = out.stat().st_size
        except OSError:
            return None
        if size <= 1024 or not self._valid_media_output(out, require_video=True, require_audio=True):
            out.unlink(missing_ok=True)
            return None
        return {
            "path": str(out),
            "filename": out.name,
            "size": size,
            "title": title,
            "bvid": bvid,
            "page": page,
            "quality": qn,
            "qualityLabel": "",
            "transcoded": False,
            "cached": True,
            "url": None,
        }

    def _drop_session(self, session: dict[str, Any]) -> None:
        proc = session.get("proc")
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except TimeoutExpired, OSError, ValueError, AttributeError:
                pass
            stderr_thread = session.get("stderrThread")
            if stderr_thread is not None:
                try:
                    stderr_thread.join(timeout=0.5)
                except AttributeError, RuntimeError:
                    pass
            stderr = getattr(proc, "stderr", None)
            if stderr is not None:
                try:
                    close = getattr(stderr, "close", None)
                    if close is not None:
                        close()
                except OSError, ValueError:
                    pass
        raw = str(session.get("dir") or "")
        if not raw:
            return
        workdir = Path(raw)
        shutil.rmtree(workdir, ignore_errors=True)
        try:
            workdir.parent.rmdir()
        except OSError:
            pass

    async def _hls_wait(self, ctx: JobContext, session: dict[str, Any]) -> None:
        proc = session.get("proc")
        duration = int(session.get("duration") or 0)
        started = time.monotonic()
        deadline = started + max(300.0, duration * 3 + 120)
        while True:
            code = proc.poll() if proc is not None else 0
            if code is not None:
                break
            if ctx.cancelled.is_set():
                self._kill_proc(proc)
                raise JobCancelled()
            if time.monotonic() > deadline:
                self._kill_proc(proc)
                raise RuntimeError("投屏封装超时，请重试")
            elapsed = time.monotonic() - started
            pct = min(0.62, 0.06 + 0.56 * elapsed / duration) if duration > 0 else 0.06
            ctx.update(stage="封装 HLS", progress=pct, message=f"正在直封音画一体流 {int(pct * 100)}%")
            await asyncio.sleep(1.0)
        if code != 0:
            raise RuntimeError("投屏封装失败：" + self._proc_tail(session))

    def _kill_proc(self, proc: Any) -> None:
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass

    def _proc_tail(self, proc: Any) -> str:
        session = proc if isinstance(proc, dict) else None
        tail = session.get("stderrTail") if session else getattr(proc, "stderrTail", None)
        if tail is not None:
            thread = session.get("stderrThread") if session else getattr(proc, "stderrThread", None)
            if thread is not None:
                try:
                    thread.join(timeout=0.25)
                except AttributeError, RuntimeError:
                    pass
            lock = session.get("stderrLock") if session else getattr(proc, "stderrLock", None)
            try:
                if lock is None:
                    raw = bytes(tail)
                else:
                    with lock:
                        raw = bytes(tail)
                return raw.decode("utf-8", "replace")[-400:]
            except TypeError, ValueError:
                pass
        target = session.get("proc") if session else proc
        stderr = getattr(target, "stderr", None)
        if stderr is None:
            return ""
        try:
            data = stderr.read() or b""
        except OSError, ValueError:
            return ""
        if isinstance(data, bytes):
            return data.decode("utf-8", "replace")[-400:]
        return str(data)[-400:]

    def _local_playlist(self, playlist: Path) -> Path:
        target = playlist.parent / "download.m3u8"
        lines: list[str] = []
        for line in playlist.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                lines.append(re.sub(r'URI="([^"]+)"', lambda m: f'URI="{Path(m.group(1)).name}"', line))
                continue
            lines.append(Path(stripped).name)
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return target

    def _remux(self, ctx: JobContext, playlist: Path, out: Path, duration: int) -> int:
        tmp = Path(self.settings.tmp_dir) / f"dl-{uuid.uuid4().hex[:8]}.mp4"
        cmd = [
            self.settings.ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-progress",
            "pipe:1",
            "-nostats",
            "-i",
            str(playlist),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(tmp),
        ]
        ctx.update(stage="转存 MP4", progress=0.65, message="正在把音画一体 m3u8 转存为 mp4")
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        tail: list[str] = []
        last_update = 0.0
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.strip()
                if line:
                    tail.append(line)
                    if len(tail) > 40:
                        tail.pop(0)
                if line.startswith("out_time_ms=") or line.startswith("out_time_us="):
                    try:
                        micros = int(line.split("=", 1)[1])
                    except ValueError:
                        continue
                    pct = min(0.97, 0.65 + 0.32 * micros / 1_000_000 / duration) if duration > 0 else 0.8
                    if time.time() - last_update > 1.0:
                        last_update = time.time()
                        ctx.update(
                            stage="转存 MP4",
                            progress=pct,
                            message=f"已转存 {micros // 1_000_000}s / {duration}s",
                        )
                if ctx.cancelled.is_set():
                    proc.kill()
                    raise JobCancelled()
        except JobCancelled:
            tmp.unlink(missing_ok=True)
            raise
        finally:
            try:
                proc.wait(timeout=10)
            except TypeError:
                proc.wait()
            except TimeoutExpired:
                try:
                    proc.kill()
                except AttributeError, OSError, ValueError:
                    pass
                try:
                    proc.wait(timeout=5)
                except AttributeError, OSError, TimeoutExpired, ValueError:
                    pass
        if ctx.cancelled.is_set():
            tmp.unlink(missing_ok=True)
            raise JobCancelled()
        if (
            proc.returncode != 0
            or not tmp.exists()
            or not self._valid_media_output(tmp, require_video=True, require_audio=True)
        ):
            tmp.unlink(missing_ok=True)
            raise RuntimeError("m3u8 转存失败：输出文件缺少可用的视频或音频轨道：" + " | ".join(tail[-6:]))
        moved = False
        try:
            ctx.check()
            shutil.move(str(tmp), str(out))
            moved = True
        except JobCancelled:
            raise
        except Exception as exc:
            raise RuntimeError(f"m3u8 转存文件写入失败：{exc}") from exc
        finally:
            if not moved:
                tmp.unlink(missing_ok=True)
        return out.stat().st_size

    def _ffmpeg_download_with_retries(
        self,
        ctx: JobContext,
        *,
        bvid: str,
        cid: int,
        qn: int,
        title: str,
        page: int,
        mode: str,
        bangumi: bool,
        ep_id: int,
        audio_qn: int | None,
    ) -> dict[str, Any]:
        suffix = "m4a" if mode == "audio" else "mp4"
        kind_tag = {"audio": "audio", "vonly": "video-only", "merged": "merged"}.get(mode, "video")
        base = (
            f"{safe_filename(title)}-{safe_bvid(bvid)}-{kind_tag}"
            if mode in ("vonly", "merged")
            else f"{safe_filename(title)}-{safe_bvid(bvid)}"
        )
        if page > 1:
            base += f"-P{page}"
        last_error = ""
        last_progress = 0.08
        for attempt in range(3):
            ctx.check()
            if attempt:
                ctx.update(stage="重新获取播放地址", progress=0.04, message=f"CDN 失败，正在重试第 {attempt + 1} 次")
                time.sleep(min(2**attempt, 4))
            try:
                play = asyncio.run(self._fetch_playurl(bvid, cid, qn, bangumi, ep_id))
                chosen, audio = self._pick_streams(play, qn, audio_qn)
            except JobCancelled:
                raise
            except Exception as exc:
                if ctx.cancelled.is_set():
                    raise JobCancelled() from exc
                last_error = str(exc)
                continue
            if mode == "audio" and audio:
                chosen = audio
            merge_audio = bool(audio) and mode in ("video", "merged")
            if mode == "merged" and play.get("dash") and not audio:
                last_error = "没有可用的音频流"
                continue
            video_candidates = _stream_candidates(chosen)
            audio_candidates = _stream_candidates(audio) if merge_audio else []
            if not video_candidates or (merge_audio and not audio_candidates):
                last_error = "视频或音频 CDN 地址为空"
                continue
            video_url = video_candidates[attempt % len(video_candidates)]
            audio_url = audio_candidates[attempt % len(audio_candidates)] if audio_candidates else ""
            filename = f"{base}-{chosen['id']}.{suffix}"
            out = self._target_path(filename)
            require_video = mode != "audio"
            require_audio = mode in ("audio", "merged") or merge_audio
            if out.exists() and self._valid_media_output(out, require_video=require_video, require_audio=require_audio):
                return {
                    "path": str(out),
                    "filename": filename,
                    "size": out.stat().st_size,
                    "title": title,
                    "bvid": bvid,
                    "cached": True,
                    "url": None,
                }
            out.unlink(missing_ok=True)
            tmp = Path(self.settings.tmp_dir) / f"dl-{uuid.uuid4().hex[:8]}.{suffix}"
            headers = self._ffmpeg_headers()
            cmd = [
                self.settings.ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-progress",
                "pipe:1",
                "-nostats",
            ]
            cmd += _ffmpeg_input_args(video_url, headers)
            if merge_audio:
                cmd += _ffmpeg_input_args(audio_url, headers)
            cmd += _stream_output_args(mode, merge_audio)
            cmd += ["-f", "mp4" if suffix == "mp4" else "ipod", str(tmp)]
            duration = max(1.0, float(chosen.get("duration") or play.get("duration") or 0))
            ctx.update(
                stage="下载中",
                progress=last_progress,
                message=f"第 {attempt + 1}/3 次 · 正在拉取 B 站 CDN 流",
            )
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            except JobCancelled:
                tmp.unlink(missing_ok=True)
                raise
            except Exception as exc:
                tmp.unlink(missing_ok=True)
                if ctx.cancelled.is_set():
                    raise JobCancelled() from exc
                last_error = str(exc)
                continue
            tail: list[str] = []
            last_update = 0.0
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    line = line.strip()
                    if line:
                        tail.append(line)
                        if len(tail) > 40:
                            tail.pop(0)
                    if line.startswith(("out_time_ms=", "out_time_us=")):
                        try:
                            micros = int(line.split("=", 1)[1])
                        except ValueError:
                            continue
                        pct = max(last_progress, min(0.97, 0.08 + 0.89 * (micros / 1_000_000 / duration)))
                        last_progress = pct
                        if time.time() - last_update > 1.0:
                            last_update = time.time()
                            ctx.update(
                                stage="下载中",
                                progress=pct,
                                message=f"已下载 {micros // 1_000_000}s / {round(duration)}s",
                            )
                    if ctx.cancelled.is_set():
                        proc.kill()
                        break
            except JobCancelled:
                proc.kill()
                raise
            except Exception as exc:
                proc.kill()
                tmp.unlink(missing_ok=True)
                if ctx.cancelled.is_set():
                    raise JobCancelled() from exc
                last_error = str(exc)
                continue
            finally:
                proc.wait()
            if ctx.cancelled.is_set():
                tmp.unlink(missing_ok=True)
                raise JobCancelled()
            if proc.returncode == 0 and self._valid_media_output(
                tmp, require_video=require_video, require_audio=require_audio
            ):
                try:
                    shutil.move(str(tmp), str(out))
                except Exception as exc:
                    tmp.unlink(missing_ok=True)
                    if ctx.cancelled.is_set():
                        raise JobCancelled() from exc
                    last_error = str(exc)
                    continue
                size = out.stat().st_size
                ctx.update(stage="完成", progress=0.99)
                return {
                    "path": str(out),
                    "filename": filename,
                    "size": size,
                    "title": title,
                    "bvid": bvid,
                    "page": page,
                    "quality": chosen["id"],
                    "cached": False,
                    "url": None,
                }
            tmp.unlink(missing_ok=True)
            last_error = " | ".join(tail[-6:]) or "输出文件缺少可用的视频轨道或音频轨道"
        raise RuntimeError(f"ffmpeg 下载失败（重试 3 次）：{last_error}")

    def _run(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        mode = payload.get("type") or "video"
        if mode in ("subtitle", "danmaku"):
            return self._run_text(ctx, payload, mode)
        bvid = payload.get("bvid") or ""
        cid = int(payload.get("cid") or 0)
        if cid <= 0 and bvid:
            cid = asyncio.run(self._fetch_cid(bvid, int(payload.get("page") or 1)))
        if cid <= 0:
            raise RuntimeError("缺少 cid，无法定位视频分P")
        qn = int(payload.get("qn") or self.settings.default_quality)
        title = payload.get("title") or bvid
        page = int(payload.get("page") or 1)
        bangumi = bool(payload.get("bangumi"))
        ep_id = int(payload.get("epId") or payload.get("ep_id") or payload.get("ep") or 0)
        if mode == "mixed":
            return self._run_mixed(ctx, payload, bvid, cid, qn, title, page, bangumi, ep_id)
        if mode == "hls":
            return self._run_hls(ctx, payload, bvid, cid, qn, title, page, ep_id=ep_id, bangumi=bangumi)

        return self._ffmpeg_download_with_retries(
            ctx,
            bvid=bvid,
            cid=cid,
            qn=qn,
            title=title,
            page=page,
            mode=mode,
            bangumi=bangumi,
            ep_id=ep_id,
            audio_qn=payload.get("audioQn"),
        )

    def _run_text(self, ctx: JobContext, payload: dict[str, Any], mode: str) -> dict[str, Any]:

        bvid = payload.get("bvid") or ""
        cid = int(payload.get("cid") or 0)
        page = int(payload.get("page") or 1)
        title = payload.get("title") or bvid
        fmt = (payload.get("format") or ("srt" if mode == "subtitle" else "ass")).lower()
        if cid <= 0 and bvid:
            cid = asyncio.run(self._fetch_cid(bvid, page))
        if cid <= 0:
            raise RuntimeError("缺少 cid，无法定位视频分P")
        base = f"{safe_filename(title)}-{safe_bvid(bvid)}"
        if page and page > 1:
            base += f"-P{page}"

        if mode == "subtitle":
            ctx.check()
            ctx.update(stage="获取字幕列表", progress=0.15)
            aid = int(payload.get("aid") or 0)
            if aid <= 0:
                detail = asyncio.run(self._fetch_detail(bvid))
                ctx.check()
                aid = int(detail.get("aid") or 0)
            items = asyncio.run(self._fetch_subtitles(bvid, cid, aid))
            ctx.check()
            if not items:
                raise RuntimeError("该视频没有可下载的字幕（AI 字幕需要登录 B 站账号获取）；可以改用 AI 转写生成字幕")
            wanted = payload.get("lang") or ""
            picked = next((item for item in items if item.get("lan") == wanted), None)
            if picked is None:
                picked = next(
                    (item for item in items if str(item.get("lan", "")).startswith(("zh", "ai-zh"))),
                    items[0],
                )
            lang = str(picked.get("lan") or "zh")
            ctx.update(stage="读取字幕", progress=0.5)
            cached = Path(self.settings.subtitle_dir) / video_service.subtitle_filename(bvid, lang)
            if not cached.exists():
                raise RuntimeError(f"字幕「{picked.get('label') or lang}」还没缓存，请先在播放页打开一次字幕")
            ctx.check()
            segments = asr_formats.parse_srt(cached.read_text(encoding="utf-8"))
            ctx.check()
            body = _FORMATTERS.get(fmt, asr_formats.to_srt)(segments)
            filename = f"{base}-{lang}.{fmt if fmt in _FORMATTERS else 'srt'}"
        else:
            ctx.check()
            ctx.update(stage="拉取弹幕", progress=0.15)
            items = asyncio.run(self._fetch_danmaku(cid))
            ctx.check()
            if not items:
                raise RuntimeError("该视频没有弹幕")
            segments = [
                asr_formats.Segment(
                    start=float(item.get("t") or 0), end=float(item.get("t") or 0) + 4.0, text=item.get("text") or ""
                )
                for item in items
                if item.get("text")
            ]
            body = _FORMATTERS.get(fmt, asr_formats.to_ass)(segments)
            filename = f"{base}-danmaku.{fmt if fmt in _FORMATTERS else 'ass'}"

        out = self._target_path(filename)
        tmp = Path(self.settings.tmp_dir) / f"dl-{uuid.uuid4().hex[:8]}.{out.suffix.lstrip('.') or 'txt'}"
        try:
            tmp.write_text(body, encoding="utf-8")
            ctx.check()
            shutil.move(str(tmp), str(out))
        except JobCancelled:
            tmp.unlink(missing_ok=True)
            raise
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        ctx.update(stage="完成", progress=0.99)
        return {
            "path": str(out),
            "filename": filename,
            "size": out.stat().st_size,
            "title": title,
            "bvid": bvid,
            "page": page,
            "kind": mode,
            "format": fmt,
            "cached": False,
            "url": None,
        }
