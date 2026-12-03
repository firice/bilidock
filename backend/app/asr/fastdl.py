import hashlib
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import ghnet

Progress = Any

_USER_AGENT = "BiliDock-ModelDownloader/1.0"
_SEGMENT_DIR_SUFFIX = ".parts"
_HASH_CHUNK = 1024 * 1024


@dataclass
class Channel:
    name: str
    url: str
    ip: str | None = None
    host: str | None = None
    direct: bool = False

    def request_headers(self) -> dict[str, str]:
        headers = {"User-Agent": _USER_AGENT}
        if self.ip and self.host:
            headers["Host"] = self.host
        return headers

    def request_extensions(self) -> dict[str, str]:
        if self.ip and self.host:
            return {"sni_hostname": self.host}
        return {}

    @property
    def label(self) -> str:
        if self.ip:
            return f"{self.name}({self.ip})"
        return self.name


@dataclass
class _Segment:
    index: int
    start: int
    end: int
    part: Path
    done: int = 0
    error: str = ""
    channel: str = ""


@dataclass
class DownloadReport:
    channel: str = ""
    bytes_total: int = 0
    seconds: float = 0.0
    segments: int = 1
    lanes: int = 1
    sha256: str = ""
    mirrors_tried: list[str] = field(default_factory=list)

    @property
    def speed_mb(self) -> float:
        if self.seconds <= 0:
            return 0.0
        return self.bytes_total / 1048576 / self.seconds


def _client(timeout: float = 60.0, *, ip_transport: bool = False) -> httpx.Client:
    transport = ghnet.GitHubIPTransport() if ip_transport else None
    return httpx.Client(
        transport=transport,
        follow_redirects=True,
        timeout=httpx.Timeout(timeout, connect=20.0),
        headers={"User-Agent": _USER_AGENT},
    )


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            block = handle.read(_HASH_CHUNK)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def channels_for(url: str, mirror_prefixes: tuple[str, ...] = ()) -> list[Channel]:
    out: list[Channel] = []
    for prefix in mirror_prefixes:
        out.append(Channel(name=f"镜像 {prefix.rstrip('/')}", url=prefix + url))
    out.append(Channel(name="直连", url=url, direct=True))

    parts = urlsplit(url)
    host = parts.hostname or ""
    if host and _is_github_host(host):
        for ip in ghnet.resolve_host_ips(host, limit=6):
            netloc = f"{ip}:443" if parts.port else ip
            out.append(
                Channel(
                    name=f"直连+IP {ip}",
                    url=parts._replace(netloc=netloc).geturl(),
                    ip=ip,
                    host=host,
                    direct=True,
                )
            )
    return out


def _is_github_host(host: str) -> bool:
    host = (host or "").lower()
    return host == "github.com" or host.endswith(".github.com") or host.endswith(".githubusercontent.com")


def probe_channel(channel: Channel, *, timeout: float = 8.0, sample_bytes: int = 64 * 1024) -> float:
    headers = channel.request_headers()
    extensions = channel.request_extensions()
    headers["Range"] = f"bytes=0-{sample_bytes}"
    try:
        with _client(timeout, ip_transport=channel.direct) as client:
            request = client.build_request("GET", channel.url, headers=headers)
            request.extensions.update(extensions)
            started = time.monotonic()
            response = client.send(request, stream=True)
            try:
                if response.status_code >= 400:
                    return 0.0
                read = 0
                for chunk in response.iter_bytes(32 * 1024):
                    read += len(chunk)
                    if read >= sample_bytes:
                        break
            finally:
                response.close()
            elapsed = max(time.monotonic() - started, 0.001)
            return read / 1024 / elapsed
    except Exception:
        return 0.0


def rank_channels(channels: list[Channel], *, timeout: float = 8.0) -> list[tuple[Channel, float]]:
    if not channels:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(channels))) as pool:
        speeds = list(pool.map(lambda ch: probe_channel(ch, timeout=timeout), channels))
    return sorted(zip(channels, speeds, strict=True), key=lambda item: item[1], reverse=True)


def _segment_paths(dest: Path, count: int) -> list[Path]:
    folder = dest.with_name(dest.name + _SEGMENT_DIR_SUFFIX)
    folder.mkdir(parents=True, exist_ok=True)
    return [folder / f"part-{index:03d}" for index in range(count)]


def _as_int(value: Any) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


def _content_length(client: httpx.Client, channel: Channel) -> int:
    headers = channel.request_headers()
    extensions = channel.request_extensions()
    headers["Range"] = "bytes=0-0"
    try:
        request = client.build_request("GET", channel.url, headers=headers)
        request.extensions.update(extensions)
        response = client.send(request)
        try:
            content_range = response.headers.get("content-range", "")
            if "/" in content_range:
                tail = content_range.rsplit("/", 1)[-1].strip()
                if tail.isdigit():
                    return int(tail)
            return _as_int(response.headers.get("content-length"))
        finally:
            response.close()
    except Exception:
        return 0


def _download_segment(
    segment: _Segment,
    channel: Channel,
    *,
    timeout: float = 60.0,
    retries: int = 4,
    on_progress: Any = None,
) -> None:
    total = segment.end - segment.start + 1
    segment.part.parent.mkdir(parents=True, exist_ok=True)
    segment.channel = channel.label
    last_error = ""
    for attempt in range(retries):
        have = segment.part.stat().st_size if segment.part.exists() else 0
        if have > total:
            segment.part.unlink(missing_ok=True)
            have = 0
        if have >= total:
            segment.done = total
            segment.channel = channel.label
            return
        headers = channel.request_headers()
        headers["Range"] = f"bytes={segment.start + have}-{segment.end}"
        try:
            with _client(timeout, ip_transport=channel.direct) as client:
                request = client.build_request("GET", channel.url, headers=headers)
                request.extensions.update(channel.request_extensions())
                response = client.send(request, stream=True)
                try:
                    if response.status_code == 416:
                        if have == total:
                            segment.done = total
                            segment.channel = channel.label
                            return
                        raise httpx.HTTPError("416 Range Not Satisfiable")
                    if response.status_code >= 400:
                        raise httpx.HTTPError(f"HTTP {response.status_code}")
                    if have and response.status_code != 206:
                        raise httpx.HTTPError("服务端未返回 206 分片响应")
                    mode = "ab" if have and response.status_code == 206 else "wb"
                    if mode == "wb":
                        segment.done = 0
                    with segment.part.open(mode) as handle:
                        for chunk in response.iter_bytes(256 * 1024):
                            if not chunk:
                                continue
                            handle.write(chunk)
                            segment.done += len(chunk)
                            if segment.done > total:
                                raise httpx.HTTPError("响应超出分片大小")
                            if on_progress:
                                on_progress(segment)
                finally:
                    response.close()
            have = segment.part.stat().st_size if segment.part.exists() else 0
            if have >= total:
                segment.done = total
                segment.channel = channel.label
                return
            last_error = f"连接中断（{have}/{total}）"
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(min(2**attempt, 8))
    segment.error = last_error
    raise RuntimeError(last_error or "分片下载失败")


def download_parallel(
    url: str,
    dest: Path,
    *,
    progress: Progress = None,
    mirror_prefixes: tuple[str, ...] = (),
    threads: int = 4,
    timeout: float = 60.0,
    retries: int = 4,
    lanes: int = 3,
    expected_sha256: str = "",
    expected_size: int = 0,
) -> DownloadReport:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    report = DownloadReport()

    candidates = channels_for(url, mirror_prefixes)
    if not candidates:
        raise RuntimeError("没有可用的下载通道")

    ranked = rank_channels(candidates)
    report.mirrors_tried = [ch.label for ch, speed in ranked]

    usable = [ch for ch, speed in ranked if speed > 0]
    if not usable:
        usable = [ch for ch, _ in ranked]
    if not usable:
        raise RuntimeError("没有可用的下载通道")
    usable = usable[: max(1, int(lanes))]

    total = 0
    for channel in usable:
        with _client(timeout, ip_transport=channel.direct) as client:
            total = _content_length(client, channel)
        if total > 0:
            break

    if total <= 0:
        channel = usable[0]
        report.channel = channel.label
        started = time.monotonic()
        try:
            _single_stream(channel, dest, progress=progress, timeout=timeout, retries=retries)
            report.bytes_total = dest.stat().st_size
            report.sha256 = sha256_of(dest)
            _verify(dest, report, expected_sha256, expected_size)
        except Exception:
            _discard_output(dest)
            raise
        report.seconds = time.monotonic() - started
        return report

    if expected_size and total != expected_size:
        raise RuntimeError(f"服务端文件大小与预期不符（{total}/{expected_size}）")

    started = time.monotonic()
    count = max(1, min(int(threads) * max(1, len(usable)), 24))
    size = (total + count - 1) // count
    parts = _segment_paths(dest, count)
    segments: list[_Segment] = []
    for index in range(count):
        start = index * size
        end = min(total - 1, start + size - 1)
        if start > end:
            continue
        segments.append(_Segment(index=index, start=start, end=end, part=parts[index]))

    done_bytes = {"value": 0}
    progress_started = time.monotonic()
    lock = threading.Lock()

    def on_progress(segment: _Segment) -> None:
        with lock:
            done_bytes["value"] = sum(seg.part.stat().st_size if seg.part.exists() else 0 for seg in segments)
            current = done_bytes["value"]
        if progress:
            fraction = min(0.99, current / total)
            elapsed = max(time.monotonic() - progress_started, 0.001)
            speed = current / 1048576 / elapsed
            progress(
                fraction,
                f"下载中 {fraction * 100:.0f}%（{current / 1048576:.1f}/{total / 1048576:.1f} MB，{speed:.1f} MB/s，{segment.channel}）",
            )

    if progress:
        lanes_text = "、".join(ch.label for ch in usable)
        progress(0.0, f"{len(usable)} 路并发：{lanes_text}，共 {count} 个分片")

    pending = list(segments)
    errors: list[str] = []
    attempts = max(1, int(retries))

    for round_no in range(attempts):
        if not pending:
            break
        assignments = [(segment, usable[(round_no + offset) % len(usable)]) for offset, segment in enumerate(pending)]
        failed: list[_Segment] = []
        workers = min(len(assignments), max(1, int(threads) * len(usable)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                (
                    segment,
                    lane,
                    pool.submit(
                        _download_segment,
                        segment,
                        lane,
                        timeout=timeout,
                        retries=1,
                        on_progress=on_progress,
                    ),
                )
                for segment, lane in assignments
            ]
            for segment, lane, future in futures:
                try:
                    future.result()
                except Exception as exc:
                    segment.error = str(exc)
                    errors.append(f"{lane.label} → {exc}")
                    failed.append(segment)
        pending = failed

    for segment in pending:
        if segment.part.exists():
            segment.part.unlink(missing_ok=True)

    missing = [seg for seg in segments if not seg.part.exists() or seg.part.stat().st_size < (seg.end - seg.start + 1)]
    if missing:
        cleanup_parts(dest)
        detail = "；".join(errors[:3]) if errors else "分片未完成"
        raise RuntimeError(f"下载未完成（{len(missing)}/{len(segments)} 个分片缺失）：{detail}")

    try:
        with dest.open("wb") as out:
            for segment in segments:
                with segment.part.open("rb") as handle:
                    while True:
                        block = handle.read(1024 * 1024)
                        if not block:
                            break
                        out.write(block)

        actual = dest.stat().st_size
        if actual != total:
            raise RuntimeError(f"合并后大小不符（{actual}/{total}）")

        report.channel = " + ".join(sorted({seg.channel for seg in segments if seg.channel})) or usable[0].label
        report.bytes_total = total
        report.seconds = time.monotonic() - started
        report.segments = count
        report.lanes = len(usable)
        report.sha256 = sha256_of(dest)
        _verify(dest, report, expected_sha256, expected_size)
    except Exception:
        _discard_output(dest)
        raise

    for segment in segments:
        segment.part.unlink(missing_ok=True)
    folder = dest.with_name(dest.name + _SEGMENT_DIR_SUFFIX)
    try:
        folder.rmdir()
    except OSError:
        pass

    if progress:
        progress(1.0, f"下载完成（{total / 1048576:.1f} MB，{report.channel}）")
    return report


def _verify(dest: Path, report: DownloadReport, expected_sha256: str, expected_size: int) -> None:
    actual = dest.stat().st_size
    if expected_size and actual != expected_size:
        raise RuntimeError(f"文件大小校验失败（{actual}/{expected_size} 字节）")
    want = (expected_sha256 or "").strip().lower()
    if not want:
        return
    if report.sha256 != want:
        raise RuntimeError(f"sha256 校验失败（实际 {report.sha256[:16]}…，期望 {want[:16]}…）")


def _single_stream(channel: Channel, dest: Path, *, progress: Progress, timeout: float, retries: int) -> None:
    part = dest.with_name(dest.name + ".part")
    last_error = ""
    for attempt in range(retries):
        have = part.stat().st_size if part.exists() else 0
        headers = channel.request_headers()
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            with _client(timeout, ip_transport=channel.direct) as client:
                request = client.build_request("GET", channel.url, headers=headers)
                request.extensions.update(channel.request_extensions())
                response = client.send(request, stream=True)
                try:
                    if response.status_code >= 400:
                        raise httpx.HTTPError(f"HTTP {response.status_code}")
                    mode = "ab" if have and response.status_code == 206 else "wb"
                    written = have if mode == "ab" else 0
                    with part.open(mode) as handle:
                        for chunk in response.iter_bytes(256 * 1024):
                            if not chunk:
                                continue
                            handle.write(chunk)
                            written += len(chunk)
                            if progress:
                                progress(0.0, f"{channel.label} 下载中… {written / 1048576:.1f} MB")
                finally:
                    response.close()
            part.replace(dest)
            return
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(min(2**attempt, 8))
    part.unlink(missing_ok=True)
    raise RuntimeError(last_error or "下载失败")


def _discard_output(dest: Path) -> None:
    Path(dest).unlink(missing_ok=True)
    cleanup_parts(dest)


def cleanup_parts(dest: Path) -> None:
    folder = Path(dest).with_name(Path(dest).name + _SEGMENT_DIR_SUFFIX)
    if folder.is_dir():
        for item in folder.glob("part-*"):
            try:
                item.unlink()
            except OSError:
                pass
        try:
            folder.rmdir()
        except OSError:
            pass


def env_threads() -> int:
    try:
        return max(1, min(8, int(os.environ.get("BILIDOCK_MODEL_THREADS", "4") or "4")))
    except (TypeError, ValueError):
        return 4


def env_lanes() -> int:
    try:
        return max(1, min(6, int(os.environ.get("BILIDOCK_MODEL_LANES", "3") or "3")))
    except (TypeError, ValueError):
        return 3
