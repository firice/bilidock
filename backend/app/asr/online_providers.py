from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

DEFAULT_TIMEOUT = 120.0
CONNECT_TIMEOUT = 15.0

VOLC_URL = "https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash"
VOLC_RESOURCE_ID = "volc.bigasr.auc_turbo"
VOLC_MODEL = "bigmodel"
VOLC_SUCCESS_CODE = "20000000"

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_MODEL = "gemini-2.0-flash"
GEMINI_PROMPT = "请把这段音频逐字转写，只输出文本"

ELEVENLABS_URL = "https://api.elevenlabs.io/v1/speech-to-text"
ELEVENLABS_MODEL = "scribe_v1"

TENCENT_URL = "https://asr.tencentcloudapi.com"
TENCENT_HOST = "asr.tencentcloudapi.com"
TENCENT_SERVICE = "asr"
TENCENT_VERSION = "2019-06-14"
TENCENT_REGION = "ap-shanghai"
TENCENT_CONTENT_TYPE = "application/json; charset=utf-8"
TENCENT_SIGNED_HEADERS = "content-type;host;x-tc-action"

SONIOX_FILES_URL = "https://api.soniox.com/v1/files"
SONIOX_TRANSCRIPTIONS_URL = "https://api.soniox.com/v1/transcriptions"
SONIOX_MODEL = "stt-rt-v3"
SONIOX_POLL_INTERVAL = 1.0
SONIOX_FAILED_STATES = ("failed", "error", "canceled", "cancelled")

ONLINE_ENGINES = ("volc", "gemini", "elevenlabs", "tencent", "soniox")

_AUDIO_FORMATS = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mpeg3": "mp3",
    "audio/wav": "wav",
    "audio/wave": "wav",
    "audio/x-wav": "wav",
    "audio/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
}

_TENCENT_VOICES = {
    "zh": "16k_zh",
    "yue": "16k_yue",
    "en": "16k_en",
    "ja": "16k_ja",
    "ko": "16k_ko",
}


PRESETS: list[dict[str, Any]] = [
    {
        "id": "siliconflow",
        "label": "硅基流动 SiliconFlow",
        "family": "openai",
        "baseUrl": "https://api.siliconflow.cn/v1",
        "models": [{"id": "FunAudioLLM/SenseVoiceSmall", "label": "SenseVoice Small（多语言，快）"}],
        "desc": "OpenAI 兼容；SenseVoice 小而快，适合中文口播与短视频",
        "keyNote": "用户自填 Key",
    },
    {
        "id": "dashscope",
        "label": "阿里云百炼 DashScope",
        "family": "openai",
        "baseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": [
            {"id": "paraformer-v2", "label": "Paraformer v2（中文长音频）"},
            {"id": "sensevoice-v1", "label": "SenseVoice v1（多语言）"},
        ],
        "desc": "OpenAI 兼容模式；模型名按百炼控制台开通情况选择",
        "keyNote": "用户自填 Key",
    },
    {
        "id": "zhipu",
        "label": "智谱 BigModel",
        "family": "openai",
        "baseUrl": "https://open.bigmodel.cn/api/paas/v4",
        "models": [{"id": "glm-asr", "label": "glm-asr（占位，需按网关实际模型名填写）"}],
        "desc": "OpenAI 兼容；智谱的语音模型名随版本变化，这里只放占位名，按网关实际开放的模型填",
        "keyNote": "用户自填 Key",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "family": "openai",
        "baseUrl": "https://openrouter.ai/api/v1",
        "models": [{"id": "openai/whisper-1", "label": "OpenAI Whisper（经 OpenRouter 转发）"}],
        "desc": "OpenAI 兼容；一个 Key 走多家模型，价格与可用性看 OpenRouter 面板",
        "keyNote": "用户自填 Key",
    },
    {
        "id": "groq",
        "label": "Groq",
        "family": "openai",
        "baseUrl": "https://api.groq.com/openai/v1",
        "models": [
            {"id": "whisper-large-v3", "label": "Whisper large-v3（准确）"},
            {"id": "whisper-large-v3-turbo", "label": "Whisper large-v3 turbo（更快）"},
        ],
        "desc": "OpenAI 兼容；推理极快，适合批量转写",
        "keyNote": "用户自填 Key",
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "family": "openai",
        "baseUrl": "https://api.deepseek.com/v1",
        "models": [{"id": "whisper-1", "label": "whisper-1（占位，按网关实际模型名填写）"}],
        "desc": "官方暂无 ASR 接口，仅作占位：把地址改成自建兼容网关即可复用这条通道",
        "keyNote": "用户自填 Key",
    },
    {
        "id": "vllm",
        "label": "本地 vLLM / faster-whisper server",
        "family": "openai",
        "baseUrl": "http://127.0.0.1:8000/v1",
        "models": [{"id": "whisper-1", "label": "whisper-1（按本地部署的模型名填）"}],
        "desc": "本机跑 vLLM / faster-whisper server，地址与模型按实际部署改",
        "keyNote": "用户自填 Key（本地服务通常无需）",
    },
]


class AsrProviderError(RuntimeError):
    def __init__(self, engine: str, message: str):
        super().__init__(f"{engine}: {message}")
        self.engine = engine
        self.message = message

    def __str__(self) -> str:
        return f"{self.engine}: {self.message}"


def _audio_format(mime: str) -> str:
    base = (mime or "").split(";")[0].strip().lower()
    return _AUDIO_FORMATS.get(base, "mp3")


def _filename(mime: str) -> str:
    return f"audio.{_audio_format(mime)}"


def _b64(audio: bytes) -> str:
    return base64.b64encode(audio).decode("ascii")


def _snippet(resp: httpx.Response, limit: int = 300) -> str:
    return (resp.text or "").strip().replace("\n", " ")[:limit]


def _check(resp: httpx.Response, engine: str) -> None:
    if resp.status_code in (401, 403):
        raise AsrProviderError(engine, f"鉴权失败（HTTP {resp.status_code}）：请检查 Key 是否正确")
    if resp.status_code >= 400:
        raise AsrProviderError(engine, f"HTTP {resp.status_code}：{_snippet(resp) or '上游没有返回内容'}")


def _json_of(resp: httpx.Response, engine: str) -> Any:
    try:
        return resp.json()
    except ValueError as exc:
        raise AsrProviderError(engine, f"上游返回的不是 JSON：{exc}") from exc


def _request(client: httpx.Client, engine: str, method: str, url: str, **kwargs: Any) -> httpx.Response:
    try:
        return client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        detail = str(exc).strip() or exc.__class__.__name__
        raise AsrProviderError(engine, f"网络不可达：{detail}") from exc


def _normalise_creds(creds: dict[str, str] | None) -> dict[str, str]:
    return {str(key): str(value or "").strip() for key, value in (creds or {}).items()}


def _need(engine: str, creds: dict[str, str], key: str, hint: str) -> str:
    value = (creds.get(key) or "").strip()
    if not value:
        raise AsrProviderError(engine, f"缺少 {key}（{hint}）")
    return value


def _open_client(timeout: float) -> httpx.Client:

    return httpx.Client(timeout=httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT, timeout)))


def _empty(engine: str) -> AsrProviderError:
    return AsrProviderError(engine, "没有返回文字（音频可能是纯音乐或静音）")


def _volc(client: httpx.Client, audio: bytes, mime: str, language: str, model: str, creds: dict[str, str]) -> str:
    app_id = _need("volc", creds, "appId", "火山引擎控制台的 APPID")
    token = _need("volc", creds, "token", "火山引擎控制台的 Access Token")
    headers = {
        "X-Api-App-Key": app_id,
        "X-Api-Access-Key": token,
        "X-Api-Resource-Id": VOLC_RESOURCE_ID,
        "X-Api-Sequence": "-1",
        "Content-Type": "application/json",
    }
    payload = {
        "user": {"uid": "bilidock"},
        "audio": {"format": _audio_format(mime), "data": _b64(audio)},
        "request": {"model_name": model or VOLC_MODEL, "enable_itn": True, "enable_punc": True},
    }
    resp = _request(
        client,
        "volc",
        "POST",
        VOLC_URL,
        headers=headers,
        content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    )
    _check(resp, "volc")
    code = resp.headers.get("X-Api-Status-Code", "")
    if code != VOLC_SUCCESS_CODE:
        message = resp.headers.get("X-Api-Message", "") or _snippet(resp) or "识别失败"
        raise AsrProviderError("volc", f"识别失败（X-Api-Status-Code={code or '缺失'}）：{message}")
    data = _json_of(resp, "volc")
    result = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result, dict):
        result = {}
    text = str(result.get("text") or "").strip()
    if not text:
        utterances = result.get("utterances") or []
        text = "".join(str(item.get("text") or "") for item in utterances if isinstance(item, dict)).strip()
    if not text:
        raise _empty("volc")
    return text


def _gemini_prompt(language: str) -> str:
    tag = (language or "").strip().lower()
    if tag in ("", "auto"):
        return GEMINI_PROMPT
    return f"{GEMINI_PROMPT}。音频语言：{tag}"


def _gemini(client: httpx.Client, audio: bytes, mime: str, language: str, model: str, creds: dict[str, str]) -> str:
    key = _need("gemini", creds, "apiKey", "Google AI Studio 的 API Key")
    name = (model or GEMINI_MODEL).strip()
    if name.startswith("models/"):
        name = name[len("models/") :]
    url = f"{GEMINI_BASE}/{quote(name, safe='')}:generateContent"
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": _gemini_prompt(language)},
                    {"inline_data": {"mime_type": mime or "audio/mpeg", "data": _b64(audio)}},
                ],
            }
        ]
    }
    resp = _request(client, "gemini", "POST", url, params={"key": key}, json=body)
    _check(resp, "gemini")
    data = _json_of(resp, "gemini")
    if not isinstance(data, dict):
        data = {}
    feedback = data.get("promptFeedback")
    if isinstance(feedback, dict) and feedback.get("blockReason"):
        raise AsrProviderError("gemini", f"请求被拦截：{feedback['blockReason']}")
    candidates = data.get("candidates") or []
    first = candidates[0] if candidates and isinstance(candidates[0], dict) else {}
    content = first.get("content")
    parts = (content.get("parts") if isinstance(content, dict) else None) or []
    text = "".join(str(part.get("text") or "") for part in parts if isinstance(part, dict)).strip()
    if not text:
        raise _empty("gemini")
    return text


def _elevenlabs(client: httpx.Client, audio: bytes, mime: str, language: str, model: str, creds: dict[str, str]) -> str:
    key = _need("elevenlabs", creds, "apiKey", "ElevenLabs 的 API Key")
    files = {"file": (_filename(mime), audio, mime or "audio/mpeg")}
    data = {"model_id": model or ELEVENLABS_MODEL}
    resp = _request(
        client,
        "elevenlabs",
        "POST",
        ELEVENLABS_URL,
        headers={"xi-api-key": key},
        data=data,
        files=files,
    )
    _check(resp, "elevenlabs")
    payload = _json_of(resp, "elevenlabs")
    text = str((payload.get("text") if isinstance(payload, dict) else "") or "").strip()
    if not text:
        raise _empty("elevenlabs")
    return text


def _tc3_canonical_request(action: str, payload: str, *, host: str = TENCENT_HOST) -> str:

    canonical_headers = f"content-type:{TENCENT_CONTENT_TYPE}\nhost:{host}\nx-tc-action:{action.lower()}\n"
    hashed_payload = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return "\n".join(["POST", "/", "", canonical_headers, TENCENT_SIGNED_HEADERS, hashed_payload])


def _tc3_sign(
    secret_id: str,
    secret_key: str,
    action: str,
    payload: str,
    region: str = TENCENT_REGION,
    *,
    timestamp: int | None = None,
    service: str = TENCENT_SERVICE,
    host: str = TENCENT_HOST,
) -> str:

    stamp = int(time.time()) if timestamp is None else int(timestamp)
    date = datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%d")
    canonical_request = _tc3_canonical_request(action, payload, host=host)
    scope = f"{date}/{service}/tc3_request"
    string_to_sign = "\n".join(
        [
            "TC3-HMAC-SHA256",
            str(stamp),
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    key_date = hmac.new(("TC3" + secret_key).encode("utf-8"), date.encode("utf-8"), hashlib.sha256).digest()
    key_service = hmac.new(key_date, service.encode("utf-8"), hashlib.sha256).digest()
    key_signing = hmac.new(key_service, b"tc3_request", hashlib.sha256).digest()
    signature = hmac.new(key_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return (
        f"TC3-HMAC-SHA256 Credential={secret_id}/{scope}, SignedHeaders={TENCENT_SIGNED_HEADERS}, Signature={signature}"
    )


def _tencent_headers(
    secret_id: str,
    secret_key: str,
    action: str,
    payload: str,
    *,
    region: str = TENCENT_REGION,
    timestamp: int | None = None,
) -> dict[str, str]:
    stamp = int(time.time()) if timestamp is None else int(timestamp)
    return {
        "Authorization": _tc3_sign(secret_id, secret_key, action, payload, region, timestamp=stamp),
        "Content-Type": TENCENT_CONTENT_TYPE,
        "Host": TENCENT_HOST,
        "X-TC-Action": action,
        "X-TC-Timestamp": str(stamp),
        "X-TC-Version": TENCENT_VERSION,
        "X-TC-Region": region,
    }


def _tencent_voice_type(language: str) -> str:
    tag = (language or "").split("-")[0].strip().lower()
    return _TENCENT_VOICES.get(tag, "16k_zh")


def _tencent(client: httpx.Client, audio: bytes, mime: str, language: str, model: str, creds: dict[str, str]) -> str:
    secret_id = _need("tencent", creds, "secretId", "腾讯云 SecretId")
    secret_key = _need("tencent", creds, "secretKey", "腾讯云 SecretKey")
    payload = {
        "EngSerViceType": _tencent_voice_type(language),
        "SourceType": 1,
        "VoiceFormat": _audio_format(mime),
        "Data": _b64(audio),
        "DataLen": len(audio),
    }
    body = json.dumps(payload, ensure_ascii=False)
    headers = _tencent_headers(secret_id, secret_key, "SentenceRecognition", body)
    resp = _request(client, "tencent", "POST", TENCENT_URL, headers=headers, content=body.encode("utf-8"))
    _check(resp, "tencent")
    data = _json_of(resp, "tencent")
    response = data.get("Response") if isinstance(data, dict) else None
    if not isinstance(response, dict):
        raise AsrProviderError("tencent", "上游返回里没有 Response")
    error = response.get("Error") or {}
    if error:
        raise AsrProviderError(
            "tencent",
            f"识别失败（{error.get('Code') or '错误'}）：{error.get('Message') or '未知错误'}",
        )
    text = str(response.get("Result") or "").strip()
    if not text:
        raise _empty("tencent")
    return text


def _now() -> float:
    return time.monotonic()


def _pause(seconds: float) -> None:
    if seconds > 0:
        time.sleep(seconds)


def _soniox(
    client: httpx.Client,
    audio: bytes,
    mime: str,
    language: str,
    model: str,
    creds: dict[str, str],
    timeout: float,
) -> str:
    key = _need("soniox", creds, "apiKey", "Soniox 的 API Key")
    headers = {"Authorization": f"Bearer {key}"}
    upload = _request(
        client,
        "soniox",
        "POST",
        SONIOX_FILES_URL,
        headers=headers,
        files={"file": (_filename(mime), audio, mime or "audio/mpeg")},
    )
    _check(upload, "soniox")
    uploaded = _json_of(upload, "soniox")
    file_id = str((uploaded.get("id") or uploaded.get("file_id") or "") if isinstance(uploaded, dict) else "")
    if not file_id:
        raise AsrProviderError("soniox", "上传音频失败：响应里没有文件 id")

    created = _request(
        client,
        "soniox",
        "POST",
        SONIOX_TRANSCRIPTIONS_URL,
        headers=headers,
        json={"file_id": file_id, "model": model or SONIOX_MODEL},
    )
    _check(created, "soniox")
    job = _json_of(created, "soniox")
    task_id = str((job.get("id") or "") if isinstance(job, dict) else "")
    if not task_id:
        raise AsrProviderError("soniox", "创建转写任务失败：响应里没有任务 id")

    deadline = _now() + timeout
    status = ""
    while True:
        state = _request(client, "soniox", "GET", f"{SONIOX_TRANSCRIPTIONS_URL}/{task_id}", headers=headers)
        _check(state, "soniox")
        payload = _json_of(state, "soniox")
        payload = payload if isinstance(payload, dict) else {}
        status = str(payload.get("status") or "")
        if status == "completed":
            break
        if status in SONIOX_FAILED_STATES:
            detail = payload.get("error_message") or payload.get("error") or status
            raise AsrProviderError("soniox", f"转写失败：{detail}")
        left = deadline - _now()
        if left <= 0:
            raise AsrProviderError(
                "soniox",
                f"轮询超时（{timeout:.0f}s）：任务 {task_id} 仍处于 {status or '未知'} 状态",
            )
        _pause(min(SONIOX_POLL_INTERVAL, left))

    got = _request(client, "soniox", "GET", f"{SONIOX_TRANSCRIPTIONS_URL}/{task_id}/transcript", headers=headers)
    _check(got, "soniox")
    transcript = _json_of(got, "soniox")
    tokens = (transcript.get("tokens") or []) if isinstance(transcript, dict) else []
    text = "".join(str(token.get("text") or "") for token in tokens if isinstance(token, dict)).strip()
    if not text:
        raise _empty("soniox")
    return text


def transcribe_online(
    engine_id: str,
    audio: bytes,
    *,
    mime: str,
    language: str = "auto",
    model: str = "",
    creds: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> str:

    engine = (engine_id or "").strip().lower()
    if engine not in ONLINE_ENGINES:
        raise AsrProviderError(engine or "unknown", "未知的在线引擎")
    if not audio:
        raise AsrProviderError(engine, "音频为空，无法识别")
    bag = _normalise_creds(creds)
    mime = (mime or "").strip() or "audio/mpeg"
    language = (language or "").strip().lower() or "auto"
    model = (model or "").strip()
    total = float(timeout) if timeout and timeout > 0 else DEFAULT_TIMEOUT
    with _open_client(total) as client:
        if engine == "volc":
            return _volc(client, audio, mime, language, model, bag)
        if engine == "gemini":
            return _gemini(client, audio, mime, language, model, bag)
        if engine == "elevenlabs":
            return _elevenlabs(client, audio, mime, language, model, bag)
        if engine == "tencent":
            return _tencent(client, audio, mime, language, model, bag)
        return _soniox(client, audio, mime, language, model, bag, total)
