from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .formats import Segment, Transcript
from .urls import normalize_openai_base_url

Progress = Callable[[float, str], None]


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

        self.base_url = normalize_openai_base_url(base_url or settings.openai_base_url)
        self.api_key = api_key or settings.openai_api_key
        self.name = name or "openai"
        self.model_name = model or getattr(settings, "openai_asr_model", "") or "whisper-1"
        self._client = client

    def is_available(self) -> tuple[bool, str]:
        if not self.api_key:
            return False, "未配置密钥，无法使用该在线识别服务"
        if not self.base_url:
            return False, "未配置接口地址（base URL）"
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
            body = resp.text[:500]
            raise TranscribeError(f"远程 ASR 请求失败（HTTP {resp.status_code}）：{body}")
        try:
            return resp.json()
        except Exception as exc:
            raise TranscribeError("远程 ASR 返回了非 JSON 响应") from exc


def _split_audio(src: Path, out_dir: Path, ffmpeg_bin: str, chunk_seconds: int) -> list[Path]:
    ffmpeg = _ffmpeg_path(ffmpeg_bin)
    pattern = str(out_dir / "chunk-%03d.mp3")
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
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


def extract_audio(
    src: str | Path,
    dest: Path,
    *,
    ffmpeg_bin: str = "ffmpeg",
    headers: dict[str, str] | None = None,
    timeout: int = 900,
) -> Path:
    dest = Path(dest)
    if dest.exists() and dest.stat().st_size > 1024:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = _ffmpeg_path(ffmpeg_bin)
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    source = str(src)
    if source.startswith(("http://", "https://")):
        header_lines = ""
        for key, value in (headers or {}).items():
            header_lines += f"{key}: {value}\r\n"
        if header_lines:
            cmd += ["-headers", header_lines]
        cmd += ["-user_agent", (headers or {}).get("User-Agent", "Mozilla/5.0")]
        cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]

    def run(output: Path, codec: str, fmt: str) -> subprocess.CompletedProcess[str]:
        command = [
            *cmd,
            "-i",
            source,
            "-vn",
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


def probe_duration(path: str | Path, ffprobe_bin: str = "ffprobe") -> float:
    probe = shutil.which(ffprobe_bin) or (ffprobe_bin if Path(ffprobe_bin).exists() else None)
    if not probe:
        return 0.0
    try:
        proc = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0:
            return 0.0
        import json

        return float((json.loads(proc.stdout or "{}").get("format") or {}).get("duration") or 0)
    except Exception:
        return 0.0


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
