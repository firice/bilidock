from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .engine import BaseTranscriber, Progress, TranscribeError, TranscribeOptions
from .formats import Segment, Transcript

SAMPLE_RATE = 16000
FRAME_BYTES = 1280
IAT_PATH = "/v2/iat"
SENTENCE_END = re.compile(r"[^。！？!?；;…\n]+[。！？!?；;…\n]*|[。！？!?；;…\n]+")


def build_auth_url(host: str, api_key: str, api_secret: str, *, date: str | None = None) -> str:

    stamp = date or datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S GMT")
    origin = f"host: {host}\ndate: {stamp}\nGET {IAT_PATH} HTTP/1.1"
    signature = base64.b64encode(hmac.new(api_secret.encode(), origin.encode(), hashlib.sha256).digest()).decode()
    authorization = base64.b64encode(
        f'api_key="{api_key}", algorithm="hmac-sha256", headers="host date request-line", '
        f'signature="{signature}"'.encode()
    ).decode()
    return f"wss://{host}{IAT_PATH}?authorization={quote(authorization)}&date={quote(stamp)}&host={host}"


def frame_payload(status: int, audio: bytes, app_id: str, language: str, first: bool) -> str:
    data: dict[str, Any] = {
        "data": {
            "status": status,
            "format": f"audio/L16;rate={SAMPLE_RATE}",
            "encoding": "raw",
            "audio": base64.b64encode(audio).decode() if audio else "",
        }
    }
    if first:
        data["common"] = {"app_id": app_id}
        data["business"] = {
            "language": language or "zh_cn",
            "domain": "iat",
            "accent": "mandarin",
            "vad_eos": 3000,
            "dwa": "wpgs",
            "nunum": 1,
            "ptt": 1,
        }
    return json.dumps(data, ensure_ascii=False)


def merge_result(state: dict[int, str], result: dict[str, Any]) -> str:

    words = "".join((item.get("cw") or [{}])[0].get("w", "") for item in (result.get("ws") or []))
    if result.get("pgs") == "rpl" and isinstance(result.get("rg"), list) and len(result["rg"]) == 2:
        low, high = int(result["rg"][0]), int(result["rg"][1])
        for key in [k for k in state if low <= k <= high]:
            del state[key]
    seq = result.get("sn")
    if seq is not None:
        state[int(seq)] = words
    return "".join(state[key] for key in sorted(state))


def split_sentences(text: str, start: float, end: float) -> list[Segment]:

    pieces = [p.strip() for p in SENTENCE_END.findall(text or "") if p.strip()]
    if not pieces:
        return []
    total = sum(len(p) for p in pieces) or 1
    span = max(0.4, end - start)
    segments: list[Segment] = []
    cursor = start
    for piece in pieces:
        length = max(0, len(piece)) / total
        seg_end = cursor + span * length
        segments.append(Segment(start=round(cursor, 2), end=round(seg_end, 2), text=piece))
        cursor = seg_end
    return segments


def to_pcm(src: Path, out: Path, ffmpeg_bin: str) -> Path:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "s16le",
        str(out),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=1800, check=False)
    except FileNotFoundError as exc:
        raise TranscribeError(f"找不到 ffmpeg（{ffmpeg_bin}），无法把音频转成讯飞要求的 PCM") from exc
    except subprocess.TimeoutExpired as exc:
        raise TranscribeError("ffmpeg 转码 PCM 超时") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or b"").decode("utf-8", "ignore")[-400:]
        raise TranscribeError(f"ffmpeg 转码 PCM 失败：{detail.strip() or '未知错误'}")
    return out


class XfyunTranscriber(BaseTranscriber):
    name = "xfyun"
    model_name = "讯飞 IAT"

    def __init__(self, settings):
        self.settings = settings
        self.model_name = "讯飞 IAT"

    def is_available(self) -> tuple[bool, str]:
        import importlib.util

        if importlib.util.find_spec("websockets") is None:
            return False, "缺少 websockets 依赖，请重新构建镜像"
        ffmpeg = self.settings.ffmpeg_bin
        if not (Path(ffmpeg).exists() or _which(ffmpeg)):
            return False, f"找不到 ffmpeg（{ffmpeg}），讯飞听写需要先把音频转成 PCM"
        if not (self.settings.xfyun_api_key and self.settings.xfyun_api_secret):
            return False, "未配置讯飞 APPID / APIKey / APISecret"
        return True, ""

    def transcribe(self, audio_path: Path, options: TranscribeOptions, progress: Progress | None = None) -> Transcript:
        language = _language_code(options.language)
        chunk_seconds = max(10, int(self.settings.xfyun_chunk_seconds or 55))
        with tempfile.TemporaryDirectory(prefix="bilidock-xfyun-") as tmp:
            pcm_path = to_pcm(audio_path, Path(tmp) / "audio.pcm", self.settings.ffmpeg_bin)
            pcm = pcm_path.read_bytes()
            if not pcm:
                raise TranscribeError("音频转码后为空，无法识别")
            total_seconds = len(pcm) / (SAMPLE_RATE * 2)
            chunk_bytes = chunk_seconds * SAMPLE_RATE * 2
            segments: list[Segment] = []
            offset = 0.0
            index = 0
            while offset < total_seconds:
                piece = pcm[int(offset * SAMPLE_RATE * 2) : int(offset * SAMPLE_RATE * 2) + chunk_bytes]
                index += 1
                if progress:
                    share = min(0.98, offset / max(total_seconds, 0.001))
                    progress(share, f"讯飞听写 {index} 段（{int(offset)}s）")
                text = self._recognise(piece, language)
                span_end = min(total_seconds, offset + chunk_seconds)
                segments.extend(split_sentences(text, offset, span_end))
                offset = span_end
            if not segments:
                raise TranscribeError("讯飞听写没有返回文字（音频可能是纯音乐或静音）")
        if progress:
            progress(1.0, "识别完成")
        return Transcript(
            segments=segments,
            language=language or "zh_cn",
            language_probability=0.0,
            duration=total_seconds,
            provider=self.name,
            model=self.model_name,
        )

    def _recognise(self, pcm: bytes, language: str) -> str:
        from websockets.sync.client import connect

        ssl_context = _ssl_context()

        settings = self.settings
        url = build_auth_url(settings.xfyun_host, settings.xfyun_api_key, settings.xfyun_api_secret)
        state: dict[int, str] = {}
        text = ""
        delay = max(0.0, float(getattr(settings, "xfyun_push_delay", 0.02) or 0))
        try:
            with connect(url, open_timeout=20, close_timeout=5, max_size=None, ssl=ssl_context) as ws:
                first = True
                for start in range(0, len(pcm), FRAME_BYTES):
                    frame = pcm[start : start + FRAME_BYTES]
                    ws.send(frame_payload(0 if first else 1, frame, settings.xfyun_app_id, language, first))
                    first = False
                    if delay:
                        time.sleep(delay)
                    text, finished = self._drain(ws, state, text)
                    if finished:
                        break
                if not finished:
                    ws.send(frame_payload(2, b"", settings.xfyun_app_id, language, False))
                    deadline = time.time() + 30
                    while time.time() < deadline and not finished:
                        text, finished = self._drain(ws, state, text, block=0.5)
        except TranscribeError:
            raise
        except Exception as exc:
            raise TranscribeError(f"讯飞听写连接失败：{exc}") from exc
        return text

    def _drain(self, ws, state: dict[int, str], text: str, *, block: float = 0.0) -> tuple[str, bool]:

        finished = False
        try:
            if block:
                payloads = [ws.recv(timeout=block)]
            else:
                payloads = []
                while True:
                    try:
                        payloads.append(ws.recv(timeout=0.001))
                    except TimeoutError:
                        break
        except TimeoutError:
            return text, False
        for raw in payloads:
            try:
                data = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if data.get("code") not in (0, None):
                raise TranscribeError(f"讯飞返回错误 {data.get('code')}：{data.get('message') or '识别失败'}")
            body = data.get("data") or {}
            result = body.get("result")
            if result:
                merged = merge_result(state, result)
                if merged != text:
                    text = merged
            if body.get("status") == 2:
                finished = True
        return text, finished


def _ssl_context():

    import ssl

    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _which(binary: str) -> str:
    import shutil

    return shutil.which(binary) or ""


def _language_code(language: str | None) -> str:
    value = (language or "").strip().lower()
    if value in ("en", "english"):
        return "en_us"
    return "zh_cn"
