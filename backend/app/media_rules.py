from __future__ import annotations

import asyncio
import re
import subprocess
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .asr.engine import FFMPEG_PROTOCOL_WHITELIST, _looks_like_manifest_or_text

_SILENCE_START = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SILENCE_END = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")


class RuleError(RuntimeError):
    pass


def _validate_local_media_input(path: Path) -> None:
    if path.is_symlink() or (path.is_file() and _looks_like_manifest_or_text(path)):
        raise RuleError("媒体输入是清单、文本或不安全的链接")


def detect_silences(
    audio_path: Path,
    ffmpeg_bin: str,
    *,
    noise_db: float = -32.0,
    min_seconds: float = 0.8,
) -> list[tuple[float, float]]:
    _validate_local_media_input(audio_path)

    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-nostdin",
        "-nostats",
        "-loglevel",
        "info",
        "-protocol_whitelist",
        FFMPEG_PROTOCOL_WHITELIST,
        "-i",
        str(audio_path),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-af",
        f"silencedetect=noise={noise_db}dB:d={min_seconds}",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, check=False)
    except FileNotFoundError as exc:
        raise RuleError(f"找不到 ffmpeg（{ffmpeg_bin}），无法检测静音") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuleError("检测静音超时") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or "")[-400:].strip()
        raise RuleError(f"检测静音失败：{detail or '未知错误'}")
    log = f"{proc.stderr or ''}\n{proc.stdout or ''}"
    ranges: list[tuple[float, float]] = []
    start: float | None = None
    for line in log.splitlines():
        hit = _SILENCE_START.search(line)
        if hit:
            start = max(0.0, float(hit.group(1)))
            continue
        hit = _SILENCE_END.search(line)
        if hit and start is not None:
            end = max(start, float(hit.group(1)))
            ranges.append((start, end))
            start = None
    return merge_ranges(ranges)


def merge_ranges(ranges: Iterable[tuple[float, float]], *, gap: float = 0.4) -> list[tuple[float, float]]:

    ordered = sorted((float(a), float(b)) for a, b in ranges if float(b) - float(a) > 0.05)
    merged: list[tuple[float, float]] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1] + gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def clamp_ranges(ranges: Iterable[tuple[float, float]], duration: float) -> list[tuple[float, float]]:

    out: list[tuple[float, float]] = []
    for start, end in ranges:
        low = max(0.0, float(start))
        high = min(float(duration), float(end)) if duration > 0 else float(end)
        if high - low > 0.05:
            out.append((low, high))
    return merge_ranges(out)


def keep_ranges(duration: float, removed: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:

    cuts = clamp_ranges(removed, duration)
    keep: list[tuple[float, float]] = []
    cursor = 0.0
    for start, end in cuts:
        if start - cursor > 0.05:
            keep.append((cursor, start))
        cursor = max(cursor, end)
    if duration - cursor > 0.05:
        keep.append((cursor, duration))
    return keep


def cut_audio(src: Path, out: Path, keep: list[tuple[float, float]], ffmpeg_bin: str) -> Path:
    _validate_local_media_input(src)
    if out.is_symlink() or (out.exists() and not out.is_file()):
        raise RuleError("音频输出路径不是普通文件")

    if not keep:
        raise RuleError("没有可保留的音频片段")
    if len(keep) == 1 and keep[0][0] <= 0.01:
        cmd = [
            ffmpeg_bin,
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
            "-c",
            "copy",
            str(out),
        ]
    else:
        parts = []
        for index, (start, end) in enumerate(keep):
            parts.append(f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{index}]")
        labels = "".join(f"[a{index}]" for index in range(len(keep)))
        filter_complex = ";".join(parts) + f";{labels}concat=n={len(keep)}:v=0:a=1[out]"
        cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-protocol_whitelist",
            FFMPEG_PROTOCOL_WHITELIST,
            "-i",
            str(src),
            "-vn",
            "-sn",
            "-dn",
            "-filter_complex",
            filter_complex,
            "-map",
            "[out]",
            str(out),
        ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600, check=False)
    except FileNotFoundError as exc:
        raise RuleError(f"找不到 ffmpeg（{ffmpeg_bin}），无法剪裁音频") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuleError("剪裁音频超时") from exc
    if proc.returncode != 0 or not out.exists() or out.stat().st_size < 512:
        detail = (proc.stderr or "")[-400:].strip()
        raise RuleError(f"剪裁音频失败：{detail or '未知错误'}")
    return out


def remap_time(value: float, keep: list[tuple[float, float]]) -> float:

    elapsed = 0.0
    for start, end in keep:
        span = end - start
        if value <= elapsed + span + 1e-6:
            return start + max(0.0, value - elapsed)
        elapsed += span
    return keep[-1][1] if keep else value


def remap_segments(segments: list[Any], keep: list[tuple[float, float]]) -> list[Any]:

    if not keep:
        return segments
    for seg in segments:
        seg.start = remap_time(float(seg.start), keep)
        seg.end = max(seg.start, remap_time(float(seg.end), keep))
    return segments


def silence_payload(ranges: list[tuple[float, float]], duration: float = 0.0) -> dict[str, Any]:

    total = sum(end - start for start, end in ranges)
    return {
        "segments": [{"start": round(a, 2), "end": round(b, 2)} for a, b in ranges],
        "count": len(ranges),
        "duration": round(duration, 2),
        "removed": round(total, 2),
    }


def rule_summary(sponsor: int, silence: list[tuple[float, float]]) -> str:
    parts = []
    if sponsor:
        parts.append(f"跳过标记片段 {sponsor} 段")
    if silence:
        parts.append(f"跳过无声 {len(silence)} 段（{sum(b - a for a, b in silence):.0f}s）")
    return "，".join(parts) if parts else ""


def temp_output(tmp_dir: Path, stem: str, suffix: str = ".m4a") -> Path:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    return tmp_dir / f"{stem}-{uuid.uuid4().hex[:8]}{suffix}"


async def analyse_silence(
    client: Any,
    settings: Any,
    bvid: str,
    cid: int,
    *,
    noise_db: float = -32.0,
    min_seconds: float = 0.8,
) -> dict[str, Any]:

    from .asr import engine as asr_engine
    from .bili import video as video_service

    play = await video_service.get_playurl(client, settings, bvid, cid, qn=32)
    audios = play.get("audios") or []
    if not audios:
        durl = (play.get("durl") or [{}])[0]
        url = durl.get("rawUrl")
    else:
        best = max(audios, key=lambda item: int(item.get("bandwidth") or 0))
        url = best.get("rawUrl")
    if not url:
        raise RuleError("拿不到音频流，无法检测静音")
    tmp_dir = Path(settings.tmp_dir)
    out = temp_output(tmp_dir, f"silence-{cid}", ".mp3")
    headers = {
        "Referer": "https://www.bilibili.com/",
        "User-Agent": settings.user_agent,
    }
    try:
        await asyncio.to_thread(
            asr_engine.extract_audio,
            url,
            out,
            ffmpeg_bin=settings.ffmpeg_bin,
            headers=headers,
            allowed_hosts=None,
            allow_unlisted_https_redirects=True,
            require_audio_stream=True,
            ffprobe_bin=settings.ffprobe_bin,
        )
        duration = await asyncio.to_thread(
            asr_engine.probe_duration,
            out,
            settings.ffprobe_bin,
        ) or float(play.get("duration") or 0)
        ranges = await asyncio.to_thread(
            detect_silences,
            out,
            settings.ffmpeg_bin,
            noise_db=noise_db,
            min_seconds=min_seconds,
        )
        return silence_payload(clamp_ranges(ranges, duration), duration)
    finally:
        out.unlink(missing_ok=True)
