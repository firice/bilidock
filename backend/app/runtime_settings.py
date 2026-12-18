from __future__ import annotations

from typing import Any

from .asr import engine as asr_engine
from .asr import engines as asr_engines
from .asr.translate_providers import PROVIDER_META as _TRANSLATE_META
from .asr.urls import normalize_openai_base_url
from .config import Settings

OVERRIDE_KEY = "settings:asr"

ALLOWED_PROVIDERS = (*asr_engines.engine_ids(), "none")

ALLOWED_TRANSLATE_PROVIDERS = tuple(item["id"] for item in _TRANSLATE_META)


LOCAL_MODELS: list[dict[str, str]] = asr_engines.models_for("local")
XFYUN_VARIANTS: list[dict[str, str]] = asr_engines.models_for("xfyun")
OPENAI_MODELS: list[dict[str, str]] = asr_engines.models_for("openai")

LANGUAGES: list[dict[str, str]] = [
    {"value": "auto", "label": "自动检测"},
    {"value": "zh", "label": "中文"},
    {"value": "en", "label": "英语"},
    {"value": "ja", "label": "日语"},
    {"value": "ko", "label": "韩语"},
]

TRANSLATE_TARGETS: list[dict[str, str]] = [
    {"value": "", "label": "不翻译"},
    {"value": "zh", "label": "中文"},
    {"value": "en", "label": "英语"},
    {"value": "ja", "label": "日语"},
]

TRANSLATE_OPTIONS: list[dict[str, str]] = [
    {
        "id": item["id"],
        "label": item["label"] + ("（需 Key）" if item["needsKey"] else "（免 Key）"),
        "desc": item["desc"],
    }
    for item in _TRANSLATE_META
]

PROVIDER_META: list[dict[str, Any]] = [
    {
        "id": item["id"],
        "label": item["label"],
        "desc": item["desc"],
        "kind": item["kind"],
        "needsKey": item["needsKey"],
        "models": item["models"],
        "credentials": item["credentials"],
    }
    for item in asr_engines.catalog()
] + [
    {
        "id": "none",
        "label": "关闭",
        "desc": "不启用语音识别，历史字幕仍可查看",
        "kind": "none",
        "needsKey": False,
        "models": [],
        "credentials": [],
    }
]

NOTES: dict[str, str] = {
    "xfyun": "讯飞听写是云端服务，没有 tiny/turbo 这类模型尺寸；那些是本地模型的规格。",
    "local": "本地 sherpa-onnx 模型首次使用时自动下载，走 GitHub 加速镜像（BILIDOCK_GH_PROXY=auto/direct/前缀）。",
    "credentials": "在线引擎的 Key 只存在服务端 SQLite（settings:asr），用于你自己发起的识别请求。",
    "translate": "B 站 Index-Translate 免 Key；OpenAI 兼容翻译使用单独模型，可选翻译专用地址 / Key，未填写时回退到主 OpenAI 凭据。",
}


SCALAR_MAP: dict[str, str] = {
    "model": "asr_model",
    "device": "asr_device",
    "computeType": "asr_compute_type",
    "language": "asr_language",
}

NESTED_MAP: dict[str, dict[str, str]] = {
    "xfyun": {
        "appId": "xfyun_app_id",
        "apiKey": "xfyun_api_key",
        "apiSecret": "xfyun_api_secret",
        "host": "xfyun_host",
    },
    "openai": {
        "baseUrl": "openai_base_url",
        "apiKey": "openai_api_key",
        "model": "openai_asr_model",
        "chatModel": "openai_chat_model",
        "timeout": "openai_timeout",
    },
    "translate": {
        "provider": "translate_provider",
        "model": "translate_model",
        "apiBase": "translate_api_base",
        "apiKey": "translate_api_key",
        "timeout": "translate_timeout",
    },
}


SECRET_FIELDS: dict[str, set[str]] = {
    "xfyun": {"apiKey", "apiSecret"},
    "openai": {"apiKey"},
    "translate": {"apiKey"},
}

WHITELIST = ("provider", *SCALAR_MAP, *NESTED_MAP)

_NUMERIC_FIELDS = {"timeout"}


def _text(value: Any) -> str:

    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    return ""


def _number(value: Any) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        number = float(value)
    except TypeError, ValueError:
        return 0.0
    return number if number > 0 else 0.0


def _has_value(value: Any) -> bool:
    return isinstance(value, (str, int, float)) and not isinstance(value, bool) and bool(str(value).strip())


def _looks_masked(value: str) -> bool:

    return "…" in value or value.startswith("已配置") or set(value) == {"*"}


def mask(secret: Any) -> str:

    text = "" if secret is None else str(secret).strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "已配置"
    return f"{text[:3]}…{text[-4:]}"


def load_overrides(store: Any) -> dict[str, Any]:

    if store is None:
        return {}
    raw = store.get(OVERRIDE_KEY) or {}
    if not isinstance(raw, dict):
        return {}
    clean: dict[str, Any] = {}
    provider = _text(raw.get("provider")).lower()
    if provider in ALLOWED_PROVIDERS:
        clean["provider"] = provider
    for key in SCALAR_MAP:
        value = _text(raw.get(key))
        if value:
            clean[key] = value
    for group, mapping in NESTED_MAP.items():
        raw_group = raw.get(group)
        if not isinstance(raw_group, dict):
            continue
        sub: dict[str, Any] = {}
        for key in mapping:
            value = raw_group.get(key)
            if key in _NUMERIC_FIELDS:
                number = _number(value)
                if number:
                    sub[key] = number
            elif _has_value(value):
                text = _text(value) if isinstance(value, str) else value
                if group == "openai" and key == "baseUrl":
                    text = normalize_openai_base_url(str(text))
                sub[key] = text
        if sub:
            if "provider" in sub:
                sub["provider"] = _text(sub["provider"]).lower()
                if sub["provider"] not in ALLOWED_TRANSLATE_PROVIDERS:
                    sub.pop("provider")
            if sub:
                clean[group] = sub
    raw_creds = raw.get("credentials")
    if isinstance(raw_creds, dict):
        kept: dict[str, dict[str, str]] = {}
        for engine_id, fields in raw_creds.items():
            key = _text(engine_id).lower()
            allowed = asr_engines.credential_keys(key)
            if not allowed or not isinstance(fields, dict):
                continue
            bucket = {f: _text(fields[f]) for f in allowed if _has_value(fields.get(f))}
            if bucket:
                kept[key] = bucket
        if kept:
            clean["credentials"] = kept
    return clean


def _validate_provider(value: str) -> str:
    provider = value.strip().lower()
    if provider not in ALLOWED_PROVIDERS:
        raise ValueError(f"未知的 ASR 引擎：{provider or '(空)'}（可选 {', '.join(ALLOWED_PROVIDERS)}）")
    return provider


def _merge(current: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:

    merged: dict[str, Any] = {key: dict(value) if isinstance(value, dict) else value for key, value in current.items()}

    if "provider" in patch:
        raw = patch["provider"]
        if raw is None:
            merged.pop("provider", None)
        else:
            provider = _text(raw)
            if provider:
                merged["provider"] = _validate_provider(provider)

    for key in SCALAR_MAP:
        if key not in patch:
            continue
        value = _text(patch[key])
        if value:
            merged[key] = value
        else:
            merged.pop(key, None)

    for group, mapping in NESTED_MAP.items():
        if group not in patch:
            continue
        raw_group = patch[group]
        if raw_group is None:
            merged.pop(group, None)
            continue
        if not isinstance(raw_group, dict):
            raise ValueError(f"{group} 必须是对象")
        target = merged.get(group)
        target = dict(target) if isinstance(target, dict) else {}
        secrets = SECRET_FIELDS.get(group, set())
        for key in mapping:
            if key not in raw_group:
                continue
            value = raw_group[key]
            if key in secrets:
                if value is None:
                    target.pop(key, None)
                    continue
                text = _text(value)
                if not text or _looks_masked(text):
                    continue
                target[key] = text
                continue
            if key in _NUMERIC_FIELDS:
                number = _number(value)
                if number:
                    target[key] = number
                else:
                    target.pop(key, None)
                continue
            text = _text(value)
            if group == "openai" and key == "baseUrl":
                text = normalize_openai_base_url(text)
            if group == "translate" and key == "apiBase" and str(target.get("provider") or "").lower() == "openai":
                text = normalize_openai_base_url(text)
            if not text:
                target.pop(key, None)
                continue
            if key == "provider":
                text = text.lower()
                if text not in ALLOWED_TRANSLATE_PROVIDERS:
                    raise ValueError(f"未知的翻译引擎：{text}（可选 {', '.join(ALLOWED_TRANSLATE_PROVIDERS)}）")
            target[key] = text
        if target:
            merged[group] = target
        else:
            merged.pop(group, None)

    if "credentials" in patch:
        raw = patch.get("credentials")
        if raw is None:
            merged.pop("credentials", None)
        elif not isinstance(raw, dict):
            raise ValueError("credentials 必须是对象")
        else:
            target = dict(merged.get("credentials") or {})
            for engine_id, fields in raw.items():
                key = _text(engine_id).lower()
                allowed = asr_engines.credential_keys(key)
                if not allowed:
                    raise ValueError(f"未知的 ASR 引擎：{key or '(空)'}")
                if fields is None:
                    target.pop(key, None)
                    continue
                if not isinstance(fields, dict):
                    raise ValueError(f"credentials.{key} 必须是对象")
                bucket = dict(target.get(key) or {})
                for field in allowed:
                    if field not in fields:
                        continue
                    value = fields[field]
                    if value is None:
                        bucket.pop(field, None)
                        continue
                    text = _text(value)
                    if not text or _looks_masked(text):
                        continue
                    bucket[field] = text
                if bucket:
                    target[key] = bucket
                else:
                    target.pop(key, None)
            if target:
                merged["credentials"] = target
            else:
                merged.pop("credentials", None)

    return merged


def save_overrides(store: Any, patch: dict[str, Any]) -> dict[str, Any]:

    if not isinstance(patch, dict):
        raise ValueError("请求体必须是 JSON 对象")
    merged = _merge(load_overrides(store), patch)
    if store is not None:
        if merged:
            store.set(OVERRIDE_KEY, merged)
        else:
            store.delete(OVERRIDE_KEY)
    return merged


def apply(settings: Settings, overrides: dict[str, Any] | None) -> Settings:

    if not isinstance(overrides, dict) or not overrides:
        return settings
    update: dict[str, Any] = {}

    provider = _text(overrides.get("provider"))
    if provider:
        update["asr_provider"] = _validate_provider(provider)

    for key, field in SCALAR_MAP.items():
        value = _text(overrides.get(key))
        if value:
            update[field] = value

    for group, mapping in NESTED_MAP.items():
        raw_group = overrides.get(group)
        if not isinstance(raw_group, dict):
            continue
        for key, field in mapping.items():
            if key in _NUMERIC_FIELDS:
                number = _number(raw_group.get(key))
                if number:
                    update[field] = number
                continue
            value = _text(raw_group.get(key))
            if not value:
                continue
            if field == "translate_provider":
                value = value.lower()
                if value not in ALLOWED_TRANSLATE_PROVIDERS:
                    raise ValueError(f"未知的翻译引擎：{value}")
            update[field] = value

    raw_creds = overrides.get("credentials")
    if isinstance(raw_creds, dict) and raw_creds:
        merged_creds = {
            str(key): dict(value)
            for key, value in (getattr(settings, "asr_credentials", None) or {}).items()
            if isinstance(value, dict)
        }
        for engine_id, fields in raw_creds.items():
            key = _text(engine_id).lower()
            allowed = set(asr_engines.credential_keys(key))
            if not allowed or not isinstance(fields, dict):
                continue
            bucket = merged_creds.get(key, {})
            for field, value in fields.items():
                if field in allowed and _text(value):
                    bucket[field] = _text(value)
            if bucket:
                merged_creds[key] = bucket
        if merged_creds:
            update["asr_credentials"] = merged_creds

    return settings.model_copy(update=update) if update else settings


def resolve(settings: Settings, store: Any = None) -> Settings:

    return apply(settings, load_overrides(store))


def current_model(settings: Settings) -> str:

    provider = (settings.asr_provider or "none").lower()
    if provider == "xfyun":
        return "iat"
    if provider == "local":
        return settings.asr_model
    if provider == "openai":
        return settings.openai_asr_model
    if provider in asr_engines.engine_ids():
        creds = (getattr(settings, "asr_credentials", None) or {}).get(provider) or {}
        if creds.get("model"):
            return creds["model"]
        models = asr_engines.models_for(provider)
        return settings.asr_model or (models[0]["id"] if models else "")
    return ""


def _probe_settings(settings: Settings, provider: str) -> dict[str, Any]:
    if provider == "none":
        return {"provider": "none", "available": False, "reason": "ASR 未启用", "model": ""}
    try:
        transcriber = asr_engine.create_transcriber(settings.model_copy(update={"asr_provider": provider}))
        available, reason = transcriber.is_available()
        model = transcriber.model_name or ""
    except Exception as exc:
        return {"provider": provider, "available": False, "reason": str(exc), "model": ""}
    return {"provider": provider, "available": bool(available), "reason": reason or "", "model": model}


def probe(settings: Settings, store: Any = None, provider: str | None = None) -> dict[str, Any]:

    effective = resolve(settings, store)
    target = _text(provider).lower() if provider is not None else (effective.asr_provider or "none").lower()
    return _probe_settings(effective, _validate_provider(target or "none"))


SECRET_CREDENTIAL_KEYS = {"apiKey", "token", "apiSecret", "secretKey", "appSecret"}


def _masked_credentials(settings: Settings) -> dict[str, dict[str, str]]:

    stored = getattr(settings, "asr_credentials", None) or {}
    out: dict[str, dict[str, str]] = {}
    if not isinstance(stored, dict):
        return out
    for engine_id, fields in stored.items():
        if not isinstance(fields, dict):
            continue
        allowed = set(asr_engines.credential_keys(engine_id))
        bucket: dict[str, str] = {}
        for key, value in fields.items():
            if allowed and key not in allowed:
                continue
            text = "" if value is None else str(value)
            bucket[key] = mask(text) if key in SECRET_CREDENTIAL_KEYS else text
        if bucket:
            out[engine_id] = bucket
    return out


def describe(settings: Settings, store: Any = None) -> dict[str, Any]:

    effective = resolve(settings, store)
    provider = (effective.asr_provider or "none").lower()
    providers = []
    for meta in PROVIDER_META:
        info = _probe_settings(effective, meta["id"])
        providers.append({**meta, "available": info["available"], "reason": info["reason"]})
    return {
        "provider": provider,
        "activeProvider": provider,
        "model": current_model(effective),
        "device": effective.asr_device,
        "computeType": effective.asr_compute_type,
        "language": effective.asr_language,
        "allowPrivateAiEndpoints": bool(getattr(effective, "allow_private_ai_endpoints", False)),
        "xfyun": {
            "appId": effective.xfyun_app_id,
            "apiKey": mask(effective.xfyun_api_key),
            "apiSecret": mask(effective.xfyun_api_secret),
            "host": effective.xfyun_host,
            "hasCredentials": bool(effective.xfyun_api_key and effective.xfyun_api_secret),
        },
        "openai": {
            "baseUrl": effective.openai_base_url,
            "apiKey": mask(effective.openai_api_key),
            "model": effective.openai_asr_model,
            "chatModel": effective.openai_chat_model,
            "timeout": effective.openai_timeout,
            "hasKey": bool(effective.openai_api_key),
        },
        "translate": {
            "provider": effective.translate_provider,
            "model": effective.translate_model,
            "apiBase": effective.translate_api_base,
            "hasKey": bool(effective.translate_api_key),
            "timeout": effective.translate_timeout,
            "options": [dict(item) for item in TRANSLATE_OPTIONS],
        },
        "retryPolicy": {
            "asrAutomaticRetry": False,
            "summaryAutomaticRetry": False,
            "translationBatchAttempts": 2,
            "translationItemFallback": True,
            "failedTranslationKeepsOriginal": True,
            "summaryAttempts": 1,
            "failedSummaryKeepsSubtitles": True,
        },
        "timeouts": {
            "openai": effective.openai_timeout,
            "translate": effective.translate_timeout,
        },
        "providers": [dict(item) for item in providers],
        "models": {item["id"]: [dict(model) for model in item["models"]] for item in asr_engines.catalog()},
        "credentials": _masked_credentials(effective),
        "notes": dict(NOTES),
        "localModels": [item["id"] for item in LOCAL_MODELS],
        "languages": [dict(item) for item in LANGUAGES],
        "translateTargets": [dict(item) for item in TRANSLATE_TARGETS],
        "llmConfigured": bool(effective.openai_api_key),
    }
