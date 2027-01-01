from __future__ import annotations

import importlib.util
import math
import shutil
import subprocess
import tempfile
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .engine import BaseTranscriber, TranscribeError, TranscribeOptions, _ffmpeg_path, probe_duration
from .formats import Segment, Transcript
from .models import CATALOG, lookup_model_dir

Progress = Callable[[float, str], None]
Decoder = Callable[[Any], str]

SAMPLE_RATE = 16000
DEFAULT_MODEL_ID = "sensevoice"
WINDOW_SECONDS = 30.0
WINDOW_SEARCH_SECONDS = 3.0
SILENCE_FRAME_SECONDS = 0.02
MIN_CHUNK_SECONDS = 2.0

_CATALOG_IDS = frozenset(item.id for item in CATALOG)
_LANG_ALIASES = {
    "cn": "zh",
    "zh-cn": "zh",
    "zh-hans": "zh",
    "cmn": "zh",
    "mandarin": "zh",
    "chinese": "zh",
    "en-us": "en",
    "en-gb": "en",
    "english": "en",
    "cantonese": "yue",
    "ja-jp": "ja",
    "japanese": "ja",
    "ko-kr": "ko",
    "korean": "ko",
}
_SENSEVOICE_LANGS = frozenset({"auto", "zh", "en", "yue", "ja", "ko"})
_AUTO_LANGS = frozenset({"", "auto", "detect", "none"})


class SherpaTranscriber(BaseTranscriber):
    name = "sherpa-onnx"

    def __init__(self, settings: Any):
        self.settings = settings
        configured = str(getattr(settings, "asr_model", "") or "").strip().lower()

        self.configured_model = configured or DEFAULT_MODEL_ID
        self.model_name = configured if configured in _CATALOG_IDS else DEFAULT_MODEL_ID

    def is_available(self) -> tuple[bool, str]:
        if importlib.util.find_spec("sherpa_onnx") is None:
            return (
                False,
                "未安装 sherpa-onnx（Docker 镜像已内置；裸机请 pip install sherpa-onnx，需 Python 3.15+）",
            )
        if self._model_path(self.model_name) is None:
            return False, f"模型未下载：{self.model_name}（设置页点下载或调用 /api/asr/local-models/download）"
        if not _has_ffmpeg(self.settings):
            return False, f"找不到 ffmpeg（{self.settings.ffmpeg_bin}），无法解码音频"
        return True, ""

    def _model_path(self, model_id: str) -> Path | None:
        return lookup_model_dir(model_id, getattr(self.settings, "data_dir", None))

    def _model_for(self, options: TranscribeOptions) -> str:
        requested = str(getattr(options, "model", "") or "").strip().lower()
        return requested if requested in _CATALOG_IDS else self.model_name

    def transcribe(self, audio_path: Path, options: TranscribeOptions, progress: Progress | None = None) -> Transcript:

        model_id = self._model_for(options)
        model_path = self._model_path(model_id)
        if model_path is None:
            raise TranscribeError(f"模型未下载：{model_id}（设置页点下载或调用 /api/asr/local-models/download）")
        if not _has_ffmpeg(self.settings):
            raise TranscribeError(f"找不到 ffmpeg（{self.settings.ffmpeg_bin}），请安装 ffmpeg 后重试")

        source = Path(audio_path)
        duration = probe_duration(source, getattr(self.settings, "ffprobe_bin", "ffprobe"))
        if progress:
            progress(0.02, "解码音频为 16kHz 单声道…")
        with tempfile.TemporaryDirectory(prefix="bilidock-sherpa-") as tmp:
            wav_path = _to_wav16k(source, Path(tmp) / "audio.wav", ffmpeg_bin=self.settings.ffmpeg_bin)
            samples = _read_wav(wav_path)
            if samples.size == 0:
                raise TranscribeError("音频为空，无法识别")
            total = float(duration or samples.size / SAMPLE_RATE)
            language = _normalize_language(options.language, model_id)
            segments = self._recognize(model_id, model_path, samples, language, options, progress)
        if progress:
            progress(1.0, "识别完成")
        return Transcript(
            segments=segments,
            language="" if language == "auto" else language,
            language_probability=0.0,
            duration=total,
            provider=self.name,
            model=model_id,
        )

    def _recognize(
        self,
        model_id: str,
        model_path: Path,
        samples: Any,
        language: str,
        options: TranscribeOptions,
        progress: Progress | None,
    ) -> list[Segment]:
        files = _model_files(model_path, prefer_int8=_prefer_int8(self.settings))
        if "tokens" not in files:
            raise TranscribeError(f"模型目录缺少 tokens.txt：{model_path}")
        decode = _load_decoder(model_id, files, self.settings, options, language)
        windows = _split_windows(samples, SAMPLE_RATE)
        total = max(1, len(windows))
        segments: list[Segment] = []
        for index, (start, end) in enumerate(windows, 1):
            try:
                text = (decode(samples[start:end]) or "").strip()
            except TranscribeError:
                raise
            except Exception as exc:
                raise TranscribeError(f"本地识别失败：{exc}") from exc
            if text:
                segments.append(Segment(start=start / SAMPLE_RATE, end=end / SAMPLE_RATE, text=text))
            if progress:
                progress(0.05 + 0.93 * index / total, f"识别中 {index}/{total} 段")
        return segments


def _has_ffmpeg(settings: Any) -> bool:
    binary = str(getattr(settings, "ffmpeg_bin", "ffmpeg") or "ffmpeg")
    return bool(shutil.which(binary) or Path(binary).exists())


def _num_threads(settings: Any) -> int:
    try:
        workers = int(getattr(settings, "asr_workers", 1) or 1)
    except TypeError, ValueError:
        workers = 1
    return max(2, min(4, workers))


def _prefer_int8(settings: Any) -> bool:
    value = str(getattr(settings, "asr_compute_type", "auto") or "auto").strip().lower()
    return value not in {"float32", "fp32", "float16", "fp16", "int8_float16"}


def _decoding_method(options: TranscribeOptions, model_id: str = "") -> str:

    if _is_paraformer(model_id) or _is_sensevoice(model_id):
        return "greedy_search"
    try:
        beam = int(getattr(options, "beam_size", 2) or 2)
    except TypeError, ValueError:
        beam = 2
    return "modified_beam_search" if beam > 1 else "greedy_search"


def _normalize_language(raw: str | None, model_id: str) -> str:
    value = str(raw or "").strip().lower().replace("_", "-")
    if value in _AUTO_LANGS:
        return "auto"
    value = _LANG_ALIASES.get(value, value)
    if _is_sensevoice(model_id):
        return value if value in _SENSEVOICE_LANGS else "auto"
    return value


def _is_sensevoice(model_id: str) -> bool:
    return "sense" in model_id


def _is_paraformer(model_id: str) -> bool:
    return "paraformer" in model_id


def _is_streaming(model_id: str) -> bool:
    return "streaming" in model_id


def _pick_onnx(candidates: list[Path], prefer_int8: bool) -> Path:
    int8 = [item for item in candidates if ".int8." in item.name]
    full = [item for item in candidates if ".int8." not in item.name]
    if prefer_int8 and int8:
        return int8[0]
    return full[0] if full else int8[0]


def _model_files(model_path: Path, *, prefer_int8: bool) -> dict[str, Path]:
    files: dict[str, Path] = {}
    tokens = model_path / "tokens.txt"
    if tokens.is_file():
        files["tokens"] = tokens
    for key, pattern in (
        ("encoder", "encoder*.onnx"),
        ("decoder", "decoder*.onnx"),
        ("joiner", "joiner*.onnx"),
    ):
        matches = sorted(model_path.glob(pattern))
        if matches:
            files[key] = _pick_onnx(matches, prefer_int8)
    standalone = sorted(
        item for item in model_path.glob("*.onnx") if not item.name.startswith(("encoder", "decoder", "joiner"))
    )
    if standalone:
        files["model"] = _pick_onnx(standalone, prefer_int8)
    return files


def _filter_kwargs(factory: Any, kwargs: dict[str, Any]) -> dict[str, Any]:

    import inspect

    try:
        params = inspect.signature(factory).parameters
    except TypeError, ValueError:
        return kwargs
    if any(param.kind is param.VAR_KEYWORD for param in params.values()):
        return kwargs
    return {key: value for key, value in kwargs.items() if key in params}


def _load_decoder(
    model_id: str, files: dict[str, Path], settings: Any, options: TranscribeOptions, language: str
) -> Decoder:
    if _is_streaming(model_id):
        return _load_online_decoder(files, settings, options)
    return _load_offline_decoder(model_id, files, settings, options, language)


def _load_offline_decoder(
    model_id: str, files: dict[str, Path], settings: Any, options: TranscribeOptions, language: str
) -> Decoder:
    import sherpa_onnx

    tokens = str(files["tokens"])
    kwargs: dict[str, Any] = {
        "num_threads": _num_threads(settings),
        "debug": False,
        "decoding_method": _decoding_method(options, model_id),
    }
    if "model" in files:
        model_path = str(files["model"])
        if _is_sensevoice(model_id):
            factory = sherpa_onnx.OfflineRecognizer.from_sense_voice
            kwargs.update({"model": model_path, "tokens": tokens, "use_itn": True, "language": language})
        elif _is_paraformer(model_id):
            factory = sherpa_onnx.OfflineRecognizer.from_paraformer

            kwargs.update({"paraformer": model_path, "tokens": tokens})
        else:
            factory = getattr(sherpa_onnx.OfflineRecognizer, "from_zipformer2_ctc", None)
            if factory is None:
                raise TranscribeError(
                    "当前 sherpa-onnx 版本没有 from_zipformer2_ctc，请升级 sherpa-onnx 或换用 Paraformer / SenseVoice 模型"
                )
            kwargs.update({"model": model_path, "tokens": tokens})
    elif {"encoder", "decoder", "joiner"} <= files.keys():
        factory = sherpa_onnx.OfflineRecognizer.from_transducer
        kwargs.update(
            {
                "encoder": str(files["encoder"]),
                "decoder": str(files["decoder"]),
                "joiner": str(files["joiner"]),
                "tokens": tokens,
            }
        )
    else:
        raise TranscribeError("无法识别的模型结构：既没有 model.onnx，也没有 encoder/decoder/joiner")

    recognizer = factory(**_filter_kwargs(factory, kwargs))

    def decode(samples: Any) -> str:
        stream = recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, samples)
        recognizer.decode_stream(stream)
        return str(stream.result.text or "")

    return decode


def _load_online_decoder(files: dict[str, Path], settings: Any, options: TranscribeOptions) -> Decoder:
    import sherpa_onnx

    missing = [key for key in ("encoder", "decoder", "joiner", "tokens") if key not in files]
    if missing:
        raise TranscribeError(f"流式模型缺少文件：{'、'.join(missing)}")
    factory = sherpa_onnx.OnlineRecognizer.from_transducer
    kwargs: dict[str, Any] = {
        "tokens": str(files["tokens"]),
        "encoder": str(files["encoder"]),
        "decoder": str(files["decoder"]),
        "joiner": str(files["joiner"]),
        "num_threads": _num_threads(settings),
        "sample_rate": SAMPLE_RATE,
        "feature_dim": 80,
        "decoding_method": _decoding_method(options, "streaming"),
        "enable_endpoint_detection": True,
        "rule1_min_trailing_silence": 2.4,
        "rule2_min_trailing_silence": 1.2,
        "rule3_min_utterance_length": 20.0,
    }
    recognizer = factory(**_filter_kwargs(factory, kwargs))
    step = SAMPLE_RATE // 10

    def decode(samples: Any) -> str:
        stream = recognizer.create_stream()
        pieces: list[str] = []
        for offset in range(0, len(samples), step):
            stream.accept_waveform(SAMPLE_RATE, samples[offset : offset + step])
            while recognizer.is_ready(stream):
                recognizer.decode_stream(stream)
            if recognizer.is_endpoint(stream):
                text = str(recognizer.get_result(stream) or "").strip()
                if text:
                    pieces.append(text)
                recognizer.reset(stream)
        tail = str(recognizer.get_result(stream) or "").strip()
        if tail:
            pieces.append(tail)
        text = ""
        for piece in pieces:
            text = _join_text(text, piece)
        return text

    return decode


def _join_text(left: str, right: str) -> str:
    if not left:
        return right
    if not right:
        return left
    if left[-1].isascii() and right[0].isascii():
        return left + " " + right
    return left + right


def _to_wav16k(src: Path, dest: Path, *, ffmpeg_bin: str = "ffmpeg", timeout: int = 1800) -> Path:

    ffmpeg = _ffmpeg_path(ffmpeg_bin)
    dest.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(dest),
    ]
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        dest.unlink(missing_ok=True)
        raise TranscribeError("音频解码超时") from exc
    if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size <= 1024:
        dest.unlink(missing_ok=True)
        detail = (proc.stderr or "")[-500:]
        raise TranscribeError(f"音频解码失败（ffmpeg 返回 {proc.returncode}）：{detail}")
    return dest


def _read_wav(path: Path) -> Any:

    import numpy as np

    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())
    if rate != SAMPLE_RATE:
        raise TranscribeError(f"采样率不是 {SAMPLE_RATE}Hz：{rate}")
    if width != 2:
        raise TranscribeError(f"不支持的采样位宽：{width * 8} bit")
    if not raw:
        return np.zeros(0, dtype=np.float32)
    data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1).astype(np.float32)
    return data


def _frame_energy(block: Any) -> float:

    total = 0.0
    count = 0
    for value in block:
        number = float(value)
        total += number * number
        count += 1
    return math.sqrt(total / count) if count else 0.0


def _split_windows(samples: Any, sample_rate: int, *, window: float = WINDOW_SECONDS) -> list[tuple[int, int]]:

    total = len(samples)
    if total <= 0:
        return []
    span = int(window * sample_rate)
    if span <= 1 or total <= span:
        return [(0, total)]
    frame = max(1, int(SILENCE_FRAME_SECONDS * sample_rate))
    tail = int(WINDOW_SEARCH_SECONDS * sample_rate)
    min_chunk = int(MIN_CHUNK_SECONDS * sample_rate)
    windows: list[tuple[int, int]] = []
    start = 0
    while total - start > span:
        target = start + span
        search_start = max(start + 1, target - tail)
        chunk = samples[search_start:target]
        usable = (len(chunk) // frame) * frame
        cut = target
        if usable > 0:
            energies = [_frame_energy(chunk[offset : offset + frame]) for offset in range(0, usable, frame)]
            quietest = min(energies)
            limit = quietest * 1.05 + 1e-12

            index = max(position for position, value in enumerate(energies) if value <= limit)
            candidate = search_start + (index + 1) * frame
            if candidate - start >= min_chunk:
                cut = candidate
        windows.append((start, cut))
        start = cut
    if total - start > 0:
        windows.append((start, total))
    return windows


__all__ = [
    "DEFAULT_MODEL_ID",
    "SAMPLE_RATE",
    "SherpaTranscriber",
]
