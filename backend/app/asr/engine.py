from __future__ import annotations

import ipaddress
import json
import math
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from ..media_token import ALLOWED_MEDIA_HOSTS
from ..url_security import UnsafeUrl, validate_remote_url_sync
from .formats import Segment, Transcript
from .urls import normalize_openai_base_url, validate_openai_base_url_sync

Progress = Callable[[float, str], None]


_REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}
_MAX_AUDIO_REDIRECTS = 3
_MAX_AUDIO_DOWNLOAD_BYTES = 512 * 1024 * 1024
_MAX_AUDIO_DOWNLOAD_SECONDS = 900.0
_DOWNLOAD_CHUNK_SIZE = 64 * 1024
_DOWNLOAD_CONNECT_TIMEOUT = 30.0
_DOWNLOAD_READ_TIMEOUT = 15.0
_DOWNLOAD_DNS_TIMEOUT = 5.0
FFMPEG_PROTOCOL_WHITELIST = "file,pipe"
_FFPROBE_TIMEOUT = 30
_MAX_AUDIO_DURATION_SECONDS = 48 * 60 * 60
_SNIFF_BYTES = 256 * 1024
_SENSITIVE_REDIRECT_HEADERS = {
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "x-api-key",
    "x-auth-token",
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "referer",
    "origin",
}
_REQUEST_HEADER_BLOCKLIST = {
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "proxy-connection",
}
_FULL_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+)$", re.IGNORECASE)
_COMPLETE_CONTENT_RANGE_RE = re.compile(r"^bytes\s+0-(\d+|\*)/(\d+)$", re.IGNORECASE)
_DNS_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="asr-dns")


class TranscribeError(RuntimeError):
    pass


class AudioExtractionError(TranscribeError):
    pass


@dataclass
class TranscribeOptions:
    language: str | None = None
    prompt: str = ""
    vad: bool = True
    beam_size: int = 5
    model: str | None = None
    initial_prompt: str = ""
    condition_on_previous_text: bool = True


class BaseTranscriber:
    name = "base"
    model_name = ""

    def is_available(self) -> tuple[bool, str]:
        return True, ""

    def transcribe(self, audio_path: Path, options: TranscribeOptions, progress: Progress | None = None) -> Transcript:
        raise NotImplementedError


_MODEL_CACHE: dict[tuple[str, str, str], Any] = {}
_MODEL_LOCK = threading.Lock()


class OpenAICompatibleTranscriber(BaseTranscriber):
    name = "openai"

    def __init__(
        self,
        settings,
        client: httpx.Client | None = None,
        *,
        base_url: str = "",
        api_key: str = "",
        model: str = "",
        name: str = "openai",
    ):
        self.settings = settings

        raw_base = normalize_openai_base_url(base_url or settings.openai_base_url)
        self.base_url = raw_base
        self.url_error = ""
        try:
            self.base_url = validate_openai_base_url_sync(
                raw_base,
                allow_private=bool(getattr(settings, "allow_private_ai_endpoints", False)),
            )
        except UnsafeUrl as exc:
            self.base_url = ""
            self.url_error = str(exc)
        self.api_key = api_key or settings.openai_api_key
        self.name = name or "openai"
        self.model_name = model or getattr(settings, "openai_asr_model", "") or "whisper-1"
        self._client = client

    def is_available(self) -> tuple[bool, str]:
        if not self.api_key:
            return False, "未配置密钥，无法使用该在线识别服务"
        if not self.base_url:
            return False, self.url_error or "未配置接口地址（base URL）"
        return True, ""

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def transcribe(self, audio_path: Path, options: TranscribeOptions, progress: Progress | None = None) -> Transcript:
        model_name = options.model or self.model_name
        if not self.api_key:
            raise TranscribeError("未配置密钥，无法使用该在线识别服务")
        duration = probe_duration(audio_path, self.settings.ffprobe_bin)
        size = audio_path.stat().st_size if audio_path.exists() else 0
        chunks: list[Path] = [audio_path]
        temp_dir: tempfile.TemporaryDirectory[str] | None = None
        chunk_seconds = 1200
        if duration > chunk_seconds or size > 24 * 1024 * 1024:
            temp_dir = tempfile.TemporaryDirectory(prefix="bilidock-asr-")
            chunks = _split_audio(audio_path, Path(temp_dir.name), self.settings.ffmpeg_bin, chunk_seconds)
        segments: list[Segment] = []
        offset = 0.0
        language = options.language if options.language not in ("auto", "detect", "") else None
        try:
            client = self._client or httpx.Client(
                timeout=httpx.Timeout(float(self.settings.openai_timeout), connect=30.0),
                headers=self._headers(),
            )
            try:
                for index, chunk in enumerate(chunks):
                    if progress:
                        progress(index / max(1, len(chunks)), f"上传第 {index + 1}/{len(chunks)} 段")
                    payload = self._request_chunk(client, chunk, model_name, language, options.prompt)
                    chunk_segments = payload.get("segments") or payload.get("utterances") or []
                    for item in chunk_segments:
                        text = (item.get("text") or "").strip()
                        if not text:
                            continue
                        start = float(item.get("start") or 0) + offset
                        end = float(item.get("end") or start) + offset
                        segments.append(Segment(start=start, end=end, text=text))
                    if not chunk_segments and payload.get("text"):
                        segments.append(
                            Segment(
                                start=offset,
                                end=offset + probe_duration(chunk, self.settings.ffprobe_bin),
                                text=str(payload["text"]).strip(),
                            )
                        )
                    offset += probe_duration(chunk, self.settings.ffprobe_bin) or 0
                    language = language or payload.get("language")
                    if progress:
                        progress((index + 1) / max(1, len(chunks)), f"已识别 {index + 1}/{len(chunks)} 段")
            finally:
                if self._client is None:
                    client.close()
        finally:
            if temp_dir is not None:
                temp_dir.cleanup()
        return Transcript(
            segments=segments,
            language=language or "",
            language_probability=0.0,
            duration=max(duration, offset),
            provider=self.name,
            model=model_name,
        )

    def _request_chunk(
        self, client: httpx.Client, chunk: Path, model: str, language: str | None, prompt: str
    ) -> dict[str, Any]:
        url = self.base_url + "/audio/transcriptions"
        data: dict[str, Any] = {
            "model": model,
            "response_format": "verbose_json",
            "timestamp_granularities[]": "segment",
        }
        if language:
            data["language"] = language
        if prompt:
            data["prompt"] = prompt[:800]
        mime = {".wav": "audio/wav", ".m4a": "audio/mp4", ".mp4": "audio/mp4"}.get(chunk.suffix.lower(), "audio/mpeg")
        with chunk.open("rb") as fh:
            files = {"file": (chunk.name, fh, mime)}
            resp = client.post(url, data=data, files=files)
        if resp.status_code == 400:
            data.pop("timestamp_granularities[]", None)
            data["response_format"] = "json"
            with chunk.open("rb") as fh:
                files = {"file": (chunk.name, fh, mime)}
                resp = client.post(url, data=data, files=files)
        if resp.status_code == 401:
            raise TranscribeError("远程 ASR 鉴权失败：API Key 无效")
        if resp.status_code >= 400:
            raise TranscribeError(f"远程 ASR 请求失败（HTTP {resp.status_code}）")
        try:
            return resp.json()
        except Exception as exc:
            raise TranscribeError("远程 ASR 返回了非 JSON 响应") from exc


def _split_audio(src: Path, out_dir: Path, ffmpeg_bin: str, chunk_seconds: int) -> list[Path]:
    if src.is_symlink() or (src.is_file() and _looks_like_manifest_or_text(src)):
        raise AudioExtractionError("音频输入是媒体清单或不安全的链接")
    ffmpeg = _ffmpeg_path(ffmpeg_bin)
    pattern = str(out_dir / "chunk-%03d.mp3")
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-protocol_whitelist",
        FFMPEG_PROTOCOL_WHITELIST,
        "-i",
        str(src),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-f",
        "segment",
        "-segment_time",
        str(chunk_seconds),
        "-c:a",
        "libmp3lame",
        "-b:a",
        "64k",
        pattern,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0:
        raise AudioExtractionError(f"切分音频失败：{proc.stderr[-500:]}")
    chunks = sorted(out_dir.glob("chunk-*.mp3"))
    if not chunks:
        raise AudioExtractionError("切分音频失败：没有生成分片")
    return chunks


def _ffmpeg_path(ffmpeg_bin: str) -> str:
    path = shutil.which(ffmpeg_bin) or (ffmpeg_bin if Path(ffmpeg_bin).exists() else None)
    if not path:
        raise AudioExtractionError(f"找不到 ffmpeg（{ffmpeg_bin}），请安装 ffmpeg 后重试")
    return path


def _resolve_public_ip(host: str, port: int, timeout: float = _DOWNLOAD_DNS_TIMEOUT) -> str:
    """Resolve *host* once and reject every non-public address."""

    try:
        literal = ipaddress.ip_address(host)
        addresses = [literal]  # type: ignore[list-item]
    except ValueError:
        future = _DNS_EXECUTOR.submit(
            socket.getaddrinfo,
            host,
            port,
            type=socket.SOCK_STREAM,
        )
        try:
            infos = future.result(timeout=max(0.1, min(_DOWNLOAD_DNS_TIMEOUT, timeout)))
        except (FutureTimeout, OSError) as exc:
            future.cancel()
            raise UnsafeUrl("无法解析音频地址") from exc
        addresses = []
        for info in infos:
            try:
                address = ipaddress.ip_address(info[4][0])
            except ValueError:
                continue
            if address not in addresses:
                addresses.append(address)
    if not addresses:
        raise UnsafeUrl("无法解析音频地址")
    for address in addresses:
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if not address.is_global:
            raise UnsafeUrl("禁止访问本地或保留网络地址")
    return str(addresses[0])


class _PinnedHostTransport(httpx.HTTPTransport):
    """Connect to a pinned IP while retaining HTTP host/SNI."""

    def __init__(self, host: str, ip: str) -> None:
        import httpcore

        super().__init__(retries=0, trust_env=False)
        pinned_host = host
        pinned_ip = ip

        class _PinnedBackend(httpcore.NetworkBackend):
            def __init__(self) -> None:
                self._backend = httpcore.SyncBackend()

            def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
                if str(host).lower().rstrip(".") != str(pinned_host).lower().rstrip("."):
                    raise OSError("拒绝连接未固定的音频下载主机")
                return self._backend.connect_tcp(
                    pinned_ip,
                    port,
                    timeout,
                    local_address,
                    socket_options,
                )

            def connect_unix_socket(self, path, timeout=None, socket_options=None):
                raise OSError("音频下载 transport 不允许 Unix socket")

        self._pool._network_backend = _PinnedBackend()


def _download_client(host: str, ip: str, timeout: float) -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(
            timeout,
            connect=min(_DOWNLOAD_CONNECT_TIMEOUT, timeout),
            read=min(_DOWNLOAD_READ_TIMEOUT, timeout),
            write=min(_DOWNLOAD_READ_TIMEOUT, timeout),
            pool=min(_DOWNLOAD_READ_TIMEOUT, timeout),
        ),
        follow_redirects=False,
        trust_env=False,
        transport=_PinnedHostTransport(host, ip),
    )


def _url_origin(value: str) -> tuple[str, str, int] | None:
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower().rstrip(".")
        if not host or parts.scheme.lower() not in {"http", "https"}:
            return None
        return parts.scheme.lower(), host, parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except ValueError:
        return None


def _headers_for_redirect(headers: dict[str, str], current: str, target: str) -> dict[str, str]:
    if _url_origin(current) == _url_origin(target):
        return headers
    redirected: dict[str, str] = {}
    for key, value in headers.items():
        lower_key = key.lower()
        if lower_key not in _SENSITIVE_REDIRECT_HEADERS:
            redirected[key] = value
            continue
        # Bilibili's signed partner CDN redirects require the public site
        # referer. Preserve only this fixed, credential-free value; arbitrary
        # referers may contain tokens or private origins and must not travel.
        if lower_key == "referer" and _is_safe_bilibili_referer(value):
            redirected[key] = value
    return redirected


def _is_safe_bilibili_referer(value: str) -> bool:
    try:
        parts = urlsplit(str(value).strip())
    except ValueError:
        return False
    return (
        parts.scheme.lower() == "https"
        and (parts.hostname or "").lower().rstrip(".") == "www.bilibili.com"
        and parts.port in (None, 443)
        and parts.path in {"", "/"}
        and not parts.query
        and not parts.fragment
        and parts.username is None
        and parts.password is None
    )


def _parse_full_content_range(value: str | None) -> tuple[int, int, int] | None:
    if value is None:
        return None
    match = _FULL_CONTENT_RANGE_RE.fullmatch(str(value).strip())
    if not match:
        return None
    start, end, total = (int(item) for item in match.groups())
    if start != 0 or end < start or total <= 0 or end != total - 1:
        return None
    return start, end, total


def _parse_complete_200_content_range(value: str | None) -> int | None:
    """Return the total size for a 200 response that describes its full body.

    Some Bilibili mcdn edges attach a redundant Content-Range header to a
    normal 200 response. Accept only a range that starts at zero and either
    ends at total - 1 or uses a wildcard end; partial or malformed ranges
    remain errors.
    """
    if value is None:
        return None
    match = _COMPLETE_CONTENT_RANGE_RE.fullmatch(str(value).strip())
    if not match:
        raise AudioExtractionError("音频服务器返回了冲突的范围信息")
    end_text, total_text = match.groups()
    total = int(total_text)
    if total <= 0 or (end_text != "*" and int(end_text) != total - 1):
        raise AudioExtractionError("音频服务器返回了冲突的范围信息")
    return total


def safe_download_to_temp(
    src: str,
    headers: dict[str, str] | None = None,
    *,
    timeout: float = 900,
    max_bytes: int = _MAX_AUDIO_DOWNLOAD_BYTES,
    max_redirects: int = _MAX_AUDIO_REDIRECTS,
    allowed_hosts: tuple[str, ...] | None = ALLOWED_MEDIA_HOSTS,
    allow_unlisted_https_redirects: bool = False,
    require_audio_stream: bool = True,
    ffprobe_bin: str = "ffprobe",
) -> Path:
    """Download media without exposing redirects or manifests to ffmpeg.

    Each hop gets a fresh client with a transport pinned to the address resolved
    immediately before that request. This prevents DNS rebinding between URL
    validation and the actual TCP connection.
    """

    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")
    if max_redirects < 0:
        raise ValueError("max_redirects must be non-negative")
    timeout = min(max(0.1, float(timeout)), _MAX_AUDIO_DOWNLOAD_SECONDS)
    max_bytes = min(max_bytes, _MAX_AUDIO_DOWNLOAD_BYTES)
    max_redirects = min(max_redirects, _MAX_AUDIO_REDIRECTS)
    deadline = time.monotonic() + timeout
    current = str(src).strip()
    request_headers = {
        str(key): str(value)
        for key, value in (headers or {}).items()
        if str(key).lower() not in _REQUEST_HEADER_BLOCKLIST
    }
    if not any(key.lower() == "accept-encoding" for key in request_headers):
        request_headers["Accept-Encoding"] = "identity"
    current_headers = request_headers
    visited_urls: set[tuple[str, str, int, str, str]] = set()
    temp_path: Path | None = None
    redirects = 0

    try:
        while True:
            try:
                # The resolver below is bounded and supplies the address used by
                # the transport, so URL validation must not perform an unbounded
                # second DNS lookup here.
                hop_hosts = allowed_hosts
                if redirects and allow_unlisted_https_redirects:
                    hop_hosts = None
                parts = validate_remote_url_sync(current, allowed_hosts=hop_hosts, allow_private=True)
            except UnsafeUrl:
                raise
            if allow_unlisted_https_redirects and parts.scheme != "https":
                raise UnsafeUrl("音频下载及重定向只允许 HTTPS")
            if allow_unlisted_https_redirects and parts.port not in (None, 443):
                raise UnsafeUrl("动态音频重定向只允许 HTTPS 443 端口")
            if time.monotonic() >= deadline:
                raise AudioExtractionError("下载音频超时")
            current_parts = urlsplit(current)
            current_key = (
                current_parts.scheme.lower(),
                (current_parts.hostname or "").lower().rstrip("."),
                current_parts.port or (443 if current_parts.scheme.lower() == "https" else 80),
                current_parts.path or "/",
                current_parts.query,
            )
            if current_key in visited_urls:
                raise AudioExtractionError("音频服务器重定向循环")
            visited_urls.add(current_key)

            remaining = max(0.1, deadline - time.monotonic())
            try:
                request_host = httpx.URL(current).host
            except httpx.InvalidURL as exc:
                raise UnsafeUrl("URL 无效") from exc
            ip = _resolve_public_ip(
                request_host,
                parts.port or (443 if parts.scheme == "https" else 80),
                timeout=remaining,
            )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AudioExtractionError("下载音频超时")
            active_client = _download_client(request_host, ip, remaining)
            response: httpx.Response | None = None
            try:
                request = active_client.build_request("GET", current, headers=current_headers)
                response = active_client.send(request, stream=True)
                status = response.status_code
                if status in _REDIRECT_STATUS_CODES:
                    location = response.headers.get("location")
                    if not location:
                        raise AudioExtractionError("音频服务器重定向缺少目标")
                    redirects += 1
                    if redirects > max_redirects:
                        raise AudioExtractionError("音频服务器重定向次数过多")
                    target = urljoin(current, location)
                    current_headers = _headers_for_redirect(current_headers, current, target)
                    current = target
                    continue
                content_range = response.headers.get("content-range")
                expected_range_length: int | None = None
                if status == 200:
                    expected_range_length = _parse_complete_200_content_range(content_range)
                elif status == 206:
                    parsed_range = _parse_full_content_range(content_range)
                    if parsed_range is None:
                        raise AudioExtractionError("音频服务器返回了不完整的范围响应")
                    expected_range_length = parsed_range[2]
                else:
                    raise AudioExtractionError(f"下载音频失败（HTTP {status}）")
                content_length = response.headers.get("content-length")
                announced: int | None = None
                if content_length is not None:
                    content_length = str(content_length).strip()
                    if not content_length or not all("0" <= char <= "9" for char in content_length):
                        raise AudioExtractionError("音频服务器返回了无效大小")
                    try:
                        announced = int(content_length)
                    except ValueError as exc:
                        raise AudioExtractionError("音频服务器返回了无效大小") from exc
                    if announced <= 0 or announced > max_bytes:
                        raise AudioExtractionError("下载音频超过大小限制")
                    if expected_range_length is not None and announced != expected_range_length:
                        raise AudioExtractionError("音频服务器返回了不一致的范围长度")
                if response.headers.get("transfer-encoding") and content_length is not None:
                    raise AudioExtractionError("音频服务器返回了冲突的长度信息")
                content_encoding = str(response.headers.get("content-encoding") or "").strip().lower()
                if content_encoding not in {"", "identity"}:
                    raise AudioExtractionError("不支持压缩音频响应")

                suffix = Path(urlsplit(current).path).suffix
                if len(suffix) > 16 or not suffix[1:].isalnum():
                    suffix = ".audio"
                with tempfile.NamedTemporaryFile(prefix="bilidock-asr-", suffix=suffix, delete=False) as handle:
                    temp_path = Path(handle.name)
                    total = 0
                    for chunk in response.iter_bytes(_DOWNLOAD_CHUNK_SIZE):
                        if time.monotonic() >= deadline:
                            raise AudioExtractionError("下载音频超时")
                        total += len(chunk)
                        if total > max_bytes:
                            raise AudioExtractionError("下载音频超过大小限制")
                        handle.write(chunk)
                if total <= 0:
                    raise AudioExtractionError("下载音频为空")
                if announced is not None and total != announced:
                    raise AudioExtractionError("下载音频长度与声明不一致")
                if expected_range_length is not None and total != expected_range_length:
                    raise AudioExtractionError("下载音频范围与实际长度不一致")
                if _looks_like_manifest_or_text(temp_path):
                    raise AudioExtractionError("远程响应是媒体清单或文本内容，不能当作音频文件直接下载")
                if require_audio_stream:
                    _require_audio_stream(temp_path, ffprobe_bin)
                return temp_path
            except AudioExtractionError:
                raise
            except (httpx.HTTPError, OSError, TimeoutError) as exc:
                raise AudioExtractionError("下载音频失败") from exc
            finally:
                if response is not None:
                    try:
                        response.close()
                    except Exception:
                        pass
                active_client.close()
    except Exception:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise


def extract_audio(
    src: str | Path,
    dest: Path,
    *,
    ffmpeg_bin: str = "ffmpeg",
    headers: dict[str, str] | None = None,
    timeout: int = 900,
    allowed_hosts: tuple[str, ...] | None = ALLOWED_MEDIA_HOSTS,
    allow_unlisted_https_redirects: bool = False,
    require_audio_stream: bool = True,
    ffprobe_bin: str = "ffprobe",
) -> Path:
    dest = Path(dest)
    if dest.is_symlink() or (dest.exists() and not dest.is_file()):
        raise AudioExtractionError("音频输出路径不是普通文件")
    dest.parent.mkdir(parents=True, exist_ok=True)
    source = str(src)
    downloaded: Path | None = None
    try:
        source_scheme = urlsplit(source).scheme.lower()
    except ValueError as exc:
        raise AudioExtractionError("音频地址无效") from exc
    if source_scheme not in {"", "http", "https"}:
        raise AudioExtractionError("只支持本地文件或 HTTP(S) 音频地址")
    is_remote = source_scheme in {"http", "https"}
    source_path = Path(source)
    if not is_remote and source_path.is_symlink():
        raise AudioExtractionError("音频输入不能是符号链接")
    if not is_remote and not source_path.is_file():
        raise AudioExtractionError("音频输入不是普通文件")
    if not is_remote and Path(source).is_file() and _looks_like_manifest_or_text(Path(source)):
        raise AudioExtractionError("本地输入是媒体清单或文本内容，不能直接转写")
    if require_audio_stream and not is_remote:
        _require_audio_stream(source, ffprobe_bin)
    ffmpeg = _ffmpeg_path(ffmpeg_bin)
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    cmd.extend(["-protocol_whitelist", FFMPEG_PROTOCOL_WHITELIST])
    if is_remote:
        try:
            downloaded = safe_download_to_temp(
                source,
                headers=headers,
                timeout=timeout,
                allowed_hosts=allowed_hosts,
                allow_unlisted_https_redirects=allow_unlisted_https_redirects,
                require_audio_stream=require_audio_stream,
                ffprobe_bin=ffprobe_bin,
            )
        except UnsafeUrl as exc:
            raise AudioExtractionError(str(exc)) from exc
        source = str(downloaded)

    def run(output: Path, codec: str, fmt: str) -> subprocess.CompletedProcess[str]:
        command = [
            *cmd,
            "-i",
            source,
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            codec,
            *(["-b:a", "48k"] if codec == "libmp3lame" else []),
            "-f",
            fmt,
            str(output),
        ]
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout)

    try:
        try:
            proc = run(dest, "libmp3lame", "mp3")
        except subprocess.TimeoutExpired as exc:
            dest.unlink(missing_ok=True)
            raise AudioExtractionError("音频提取超时") from exc
        if proc.returncode != 0 and "libmp3lame" in (proc.stderr or ""):
            wav = dest.with_suffix(".wav")
            proc = run(wav, "pcm_s16le", "wav")
            if proc.returncode == 0 and wav.exists() and wav.stat().st_size > 1024:
                return wav
            wav.unlink(missing_ok=True)
        if proc.returncode != 0 or not dest.exists() or dest.stat().st_size < 1024:
            dest.unlink(missing_ok=True)
            detail = (proc.stderr or "")[-800:]
            raise AudioExtractionError(f"音频提取失败（ffmpeg 返回 {proc.returncode}）：{detail}")
        return dest
    finally:
        if downloaded is not None:
            downloaded.unlink(missing_ok=True)


def probe_duration(path: str | Path, ffprobe_bin: str = "ffprobe") -> float:
    local_path = Path(path)
    if local_path.is_symlink() or not local_path.is_file() or _looks_like_manifest_or_text(local_path):
        return 0.0
    probe = shutil.which(ffprobe_bin) or (ffprobe_bin if Path(ffprobe_bin).exists() else None)
    if not probe:
        return 0.0
    try:
        proc = subprocess.run(
            [
                probe,
                "-v",
                "error",
                "-protocol_whitelist",
                FFMPEG_PROTOCOL_WHITELIST,
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=_FFPROBE_TIMEOUT,
        )
        if proc.returncode != 0:
            return 0.0
        payload = json.loads(proc.stdout or "{}")
        format_info = payload.get("format") if isinstance(payload, dict) else None
        raw_duration = format_info.get("duration") if isinstance(format_info, dict) else None
        if raw_duration in (None, "", "N/A"):
            return 0.0
        duration = float(raw_duration)
        return duration if math.isfinite(duration) and duration >= 0 else 0.0
    except Exception:
        return 0.0


def _require_audio_stream(path: str | Path, ffprobe_bin: str) -> None:
    probe = shutil.which(ffprobe_bin) or (ffprobe_bin if Path(ffprobe_bin).exists() else None)
    if not probe:
        raise AudioExtractionError("无法验证下载内容：未找到 ffprobe")
    try:
        proc = subprocess.run(
            [
                probe,
                "-v",
                "error",
                "-protocol_whitelist",
                FFMPEG_PROTOCOL_WHITELIST,
                "-show_entries",
                "format=format_name,duration:stream=codec_type,codec_name,channels,sample_rate,duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=_FFPROBE_TIMEOUT,
        )
        if proc.returncode != 0:
            raise AudioExtractionError("下载结果不是有效的音视频文件")
        payload = json.loads(proc.stdout or "{}")
        if not isinstance(payload, dict):
            raise AudioExtractionError("验证下载音频格式失败")
        streams = payload.get("streams")
        format_info = payload.get("format")
        if not isinstance(streams, list) or not isinstance(format_info, dict):
            raise AudioExtractionError("验证下载音频格式失败")
    except subprocess.TimeoutExpired as exc:
        raise AudioExtractionError("验证下载音频格式超时") from exc
    except AudioExtractionError:
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise AudioExtractionError("验证下载音频格式失败") from exc
    duration_raw = format_info.get("duration")
    if duration_raw not in (None, "", "N/A"):
        try:
            duration = float(duration_raw)
        except (TypeError, ValueError) as exc:
            raise AudioExtractionError("音频文件时长无效或为空") from exc
        if not math.isfinite(duration) or duration < 0:
            raise AudioExtractionError("音频文件时长无效或为空")
        if duration > _MAX_AUDIO_DURATION_SECONDS:
            raise AudioExtractionError("音频文件时长超过限制")
    audio_streams = [stream for stream in streams if isinstance(stream, dict) and stream.get("codec_type") == "audio"]
    if not any(_audio_stream_is_usable(stream) for stream in audio_streams):
        raise AudioExtractionError("音频接口返回的文件不含音频流")


def _audio_stream_is_usable(stream: dict[str, Any]) -> bool:
    codec = str(stream.get("codec_name") or "").strip().lower()
    if not codec or codec in {"unknown", "none"}:
        return False
    for key in ("channels", "sample_rate"):
        value = stream.get(key)
        if value in (None, "", "N/A"):
            continue
        try:
            number = float(value)
            if not math.isfinite(number) or number <= 0 or not number.is_integer():
                return False
        except TypeError, ValueError:
            return False
    return True


def _looks_like_manifest_or_text(path: str | Path) -> bool:
    try:
        with Path(path).open("rb") as handle:
            prefix = handle.read(_SNIFF_BYTES)
    except OSError:
        return False
    if prefix.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"BM", b"II*\x00", b"MM\x00*")):
        return True
    if prefix.startswith(b"RIFF") and prefix[8:12] == b"WEBP":
        return True
    if prefix.startswith(
        (b"PK\x03\x04", b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c", b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00", b"(\xb5/\xfd")
    ):
        return True
    if prefix.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = prefix.decode("utf-16", errors="ignore")
    elif len(prefix) >= 8 and (
        (prefix[1::2].count(0) >= len(prefix[1::2]) * 0.6) or (prefix[::2].count(0) >= len(prefix[::2]) * 0.6)
    ):
        text = prefix.decode("utf-16-le" if prefix[1] == 0 else "utf-16-be", errors="ignore")
    else:
        try:
            text = prefix.decode("utf-8-sig")
        except UnicodeDecodeError:
            return False
    normalized = text.lstrip("\ufeff \t\r\n")
    if not normalized:
        return False
    upper = normalized.upper()
    if upper.startswith(("#EXTM3U", "FFCONCAT VERSION", "[PLAYLIST]", "[REFERENCE]", "<", "{", "[")):
        return True
    sample = normalized[:512]
    return bool(sample) and all(char.isprintable() or char.isspace() for char in sample) and "\x00" not in sample


def _credentials(settings, engine_id: str) -> dict[str, str]:

    store = getattr(settings, "asr_credentials", None) or {}
    if not isinstance(store, dict):
        return {}
    creds = store.get(engine_id) or {}
    return {str(k): str(v) for k, v in creds.items() if v}


class OnlineApiTranscriber(BaseTranscriber):
    def __init__(self, settings, engine_id: str):
        self.settings = settings
        self.engine_id = engine_id
        self.name = engine_id
        self.model_name = getattr(settings, "asr_model", "") or ""

    def _required_keys(self) -> list[str]:
        from .engines import credential_keys

        return list(credential_keys(self.engine_id))

    def is_available(self) -> tuple[bool, str]:
        try:
            required = self._required_keys()
        except Exception as exc:
            return False, f"在线引擎模块不可用：{exc}"
        creds = _credentials(self.settings, self.engine_id)
        missing = [key for key in required if not creds.get(key)]
        if missing:
            return False, "缺少配置：" + "、".join(missing)
        return True, ""

    def transcribe(self, audio_path: Path, options: TranscribeOptions, progress: Progress | None = None) -> Transcript:
        from .online_providers import AsrProviderError, transcribe_online

        if progress:
            progress(0.05, "上传音频到在线识别服务")
        mime = {
            ".wav": "audio/wav",
            ".m4a": "audio/mp4",
            ".mp4": "audio/mp4",
            ".mp3": "audio/mpeg",
            ".flac": "audio/flac",
            ".ogg": "audio/ogg",
        }.get(audio_path.suffix.lower(), "audio/mpeg")
        duration = probe_duration(audio_path, self.settings.ffprobe_bin)
        try:
            text = transcribe_online(
                self.engine_id,
                audio_path.read_bytes(),
                mime=mime,
                language=options.language or "auto",
                model=options.model or self.model_name,
                creds=_credentials(self.settings, self.engine_id),
            )
        except AsrProviderError as exc:
            raise TranscribeError(str(exc)) from exc
        if progress:
            progress(1.0, "识别完成")
        clean = (text or "").strip()
        segments = [Segment(start=0.0, end=duration or 0.0, text=clean)] if clean else []
        return Transcript(
            segments=segments,
            language=options.language or "",
            language_probability=0.0,
            duration=duration,
            provider=self.engine_id,
            model=options.model or self.model_name,
        )


def create_transcriber(settings) -> BaseTranscriber:
    provider = (getattr(settings, "asr_provider", "xfyun") or "xfyun").lower()
    if provider == "xfyun":
        from .xfyun import XfyunTranscriber

        return XfyunTranscriber(settings)
    if provider == "local":
        from .local_sherpa import SherpaTranscriber

        return SherpaTranscriber(settings)
    if provider == "openai":
        return OpenAICompatibleTranscriber(settings)

    if provider in _compatible_ids():
        preset = _preset(provider) or {}
        creds = _credentials(settings, provider)
        model = creds.get("model") or ""
        if not model:
            models = preset.get("models") or []
            model = models[0]["id"] if models else "whisper-1"
        return OpenAICompatibleTranscriber(
            settings,
            base_url=creds.get("baseUrl") or preset.get("baseUrl", ""),
            api_key=creds.get("apiKey", ""),
            model=model,
            name=provider,
        )
    if provider in _online_ids():
        return OnlineApiTranscriber(settings, provider)
    raise TranscribeError("ASR 未启用（BILIDOCK_ASR_PROVIDER=none）")


def _compatible_ids() -> set[str]:
    try:
        from .online_providers import PRESETS
    except Exception:
        return set()
    return {item["id"] for item in PRESETS}


def _preset(engine_id: str) -> dict[str, Any]:
    try:
        from .online_providers import PRESETS
    except Exception:
        return {}
    for item in PRESETS:
        if item.get("id") == engine_id:
            return item
    return {}


def _online_ids() -> set[str]:
    try:
        from .online_providers import ONLINE_ENGINES
    except Exception:
        return set()
    return set(ONLINE_ENGINES)
