from __future__ import annotations

from typing import Any

_FALLBACK_LOCAL: list[dict[str, str]] = [
    {"id": "sensevoice", "label": "SenseVoice · 中英日韩粤（推荐）"},
    {"id": "paraformer", "label": "Paraformer · 中文"},
    {"id": "streaming-zipformer", "label": "Streaming Zipformer · 中英双语（流式）"},
    {"id": "zipformer-en", "label": "Zipformer · 英文"},
]


def _local_models() -> list[dict[str, Any]]:
    try:
        from .local_sherpa import CATALOG
    except Exception:
        return [dict(item) for item in _FALLBACK_LOCAL]
    out: list[dict[str, Any]] = []
    for item in CATALOG:
        label = getattr(item, "label", "") or item.get("label", "")
        langs = getattr(item, "langs", "") or item.get("langs", "")
        size = getattr(item, "size_mb", 0) or item.get("size_mb", 0)
        parts = [label or getattr(item, "id", "")]
        if langs:
            shown = " / ".join(str(code) for code in langs) if isinstance(langs, (list, tuple)) else str(langs)
            parts.append(shown)
        if size:
            parts.append(f"约 {size} MB")
        out.append({"id": getattr(item, "id", ""), "label": " · ".join(parts)})
    return out or [dict(item) for item in _FALLBACK_LOCAL]


_NATIVE: dict[str, dict[str, Any]] = {
    "volc": {
        "label": "火山引擎 · 大模型录音识别",
        "desc": "字节 Seed-ASR，中文识别准，按音频时长计费",
        "models": [{"id": "bigmodel", "label": "bigmodel · Seed-ASR"}],
        "credentials": [
            {"key": "appId", "label": "App ID", "placeholder": "应用的 APP ID"},
            {"key": "token", "label": "Access Token", "placeholder": "Access Token"},
        ],
    },
    "gemini": {
        "label": "Google Gemini",
        "desc": "多语种，支持长音频；需要能访问 googleapis.com",
        "models": [
            {"id": "gemini-2.0-flash", "label": "gemini-2.0-flash"},
            {"id": "gemini-2.5-flash", "label": "gemini-2.5-flash"},
        ],
        "credentials": [{"key": "apiKey", "label": "API Key", "placeholder": "AIza..."}],
    },
    "elevenlabs": {
        "label": "ElevenLabs Scribe",
        "desc": "多语种，标点与说话人友好",
        "models": [{"id": "scribe_v1", "label": "scribe_v1"}],
        "credentials": [{"key": "apiKey", "label": "API Key", "placeholder": "xi-api-key"}],
    },
    "tencent": {
        "label": "腾讯云 · 一句话识别",
        "desc": "中文短音频；需要 SecretId / SecretKey",
        "models": [
            {"id": "16k_zh", "label": "16k_zh · 中文普通话"},
            {"id": "16k_en", "label": "16k_en · 英语"},
        ],
        "credentials": [
            {"key": "secretId", "label": "SecretId", "placeholder": "AKID..."},
            {"key": "secretKey", "label": "SecretKey", "placeholder": "SecretKey"},
        ],
    },
    "soniox": {
        "label": "Soniox",
        "desc": "长音频异步转写，多语种",
        "models": [{"id": "stt-rt-v3", "label": "stt-rt-v3"}],
        "credentials": [{"key": "apiKey", "label": "API Key", "placeholder": "Soniox API Key"}],
    },
}

_FALLBACK_PRESETS: list[dict[str, Any]] = [
    {
        "id": "siliconflow",
        "label": "硅基流动 SiliconFlow",
        "baseUrl": "https://api.siliconflow.cn/v1",
        "models": [{"id": "FunAudioLLM/SenseVoiceSmall", "label": "SenseVoiceSmall"}],
    },
    {
        "id": "dashscope",
        "label": "阿里云百炼 DashScope",
        "baseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": [
            {"id": "paraformer-v2", "label": "paraformer-v2"},
            {"id": "sensevoice-v1", "label": "sensevoice-v1"},
        ],
    },
    {
        "id": "zhipu",
        "label": "智谱 GLM",
        "baseUrl": "https://open.bigmodel.cn/api/paas/v4",
        "models": [{"id": "glm-asr", "label": "glm-asr（按网关实际模型名填）"}],
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "baseUrl": "https://openrouter.ai/api/v1",
        "models": [{"id": "openai/whisper-1", "label": "openai/whisper-1"}],
    },
    {
        "id": "groq",
        "label": "Groq",
        "baseUrl": "https://api.groq.com/openai/v1",
        "models": [
            {"id": "whisper-large-v3", "label": "whisper-large-v3"},
            {"id": "whisper-large-v3-turbo", "label": "whisper-large-v3-turbo"},
        ],
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "baseUrl": "https://api.deepseek.com/v1",
        "models": [{"id": "whisper-1", "label": "whisper-1（官方暂无 ASR，供兼容网关）"}],
    },
    {
        "id": "vllm",
        "label": "自建 vLLM / faster-whisper",
        "baseUrl": "http://127.0.0.1:8000/v1",
        "models": [{"id": "whisper-1", "label": "whisper-1"}],
    },
]


def _presets() -> list[dict[str, Any]]:
    try:
        from .online_providers import PRESETS
    except Exception:
        return [dict(item) for item in _FALLBACK_PRESETS]
    out: list[dict[str, Any]] = []
    for item in PRESETS:
        out.append(
            {
                "id": item.get("id", ""),
                "label": item.get("label", ""),
                "baseUrl": item.get("baseUrl", ""),
                "models": [dict(model) for model in item.get("models") or []],
            }
        )
    return out or [dict(item) for item in _FALLBACK_PRESETS]


def catalog() -> list[dict[str, Any]]:

    engines: list[dict[str, Any]] = [
        {
            "id": "xfyun",
            "label": "讯飞听写",
            "kind": "online",
            "desc": "云端流式听写，免模型；填自己的 AppID / APIKey / APISecret 或使用内置 demo",
            "needsKey": False,
            "models": [{"id": "iat", "label": "iat · 标准听写"}],
            "credentials": [
                {"key": "appId", "label": "App ID", "placeholder": "可选，留空用内置 demo"},
                {"key": "apiKey", "label": "APIKey", "placeholder": "可选"},
                {"key": "apiSecret", "label": "APISecret", "placeholder": "可选"},
            ],
        },
        {
            "id": "local",
            "label": "本地 sherpa-onnx",
            "kind": "local",
            "desc": "离线推理，不联网不上传；模型按需下载（支持 GitHub 加速镜像）",
            "needsKey": False,
            "models": _local_models(),
            "credentials": [],
        },
        {
            "id": "openai",
            "label": "OpenAI 兼容",
            "kind": "online",
            "desc": "任意兼容 /audio/transcriptions 的网关，地址与 Key 自己填",
            "needsKey": True,
            "models": [
                {"id": "whisper-1", "label": "whisper-1"},
                {"id": "gpt-4o-transcribe", "label": "gpt-4o-transcribe"},
            ],
            "credentials": [
                {"key": "baseUrl", "label": "接口地址", "placeholder": "https://api.openai.com/v1"},
                {"key": "apiKey", "label": "API Key", "placeholder": "sk-..."},
            ],
        },
    ]
    reserved = {item["id"] for item in engines}
    for preset in _presets():
        if preset["id"] in reserved or preset["id"] in _NATIVE:
            continue
        reserved.add(preset["id"])
        engines.append(
            {
                "id": preset["id"],
                "label": preset["label"],
                "kind": "online",
                "desc": "OpenAI 兼容协议，填 Key 即可用",
                "needsKey": True,
                "models": preset.get("models") or [],
                "baseUrl": preset.get("baseUrl", ""),
                "credentials": [
                    {"key": "apiKey", "label": "API Key", "placeholder": "填服务商的 Key"},
                    {"key": "baseUrl", "label": "接口地址", "placeholder": preset.get("baseUrl", "")},
                ],
            }
        )
    for engine_id, meta in _NATIVE.items():
        engines.append(
            {
                "id": engine_id,
                "label": meta["label"],
                "kind": "online",
                "desc": meta["desc"],
                "needsKey": True,
                "models": meta["models"],
                "credentials": meta["credentials"],
            }
        )
    return engines


def engine_ids() -> tuple[str, ...]:
    return tuple(item["id"] for item in catalog())


def engine_by_id(engine_id: str) -> dict[str, Any] | None:
    key = (engine_id or "").lower()
    for item in catalog():
        if item["id"] == key:
            return item
    return None


def models_for(engine_id: str) -> list[dict[str, Any]]:
    engine = engine_by_id(engine_id)
    return list(engine.get("models") or []) if engine else []


def credentials_for(engine_id: str) -> list[dict[str, str]]:
    engine = engine_by_id(engine_id)
    return list(engine.get("credentials") or []) if engine else []


def credential_keys(engine_id: str) -> tuple[str, ...]:
    return tuple(item["key"] for item in credentials_for(engine_id))
