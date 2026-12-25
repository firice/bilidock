from __future__ import annotations

import json
import socket

import httpx
import pytest

from app import runtime_settings
from app.asr.manager import AsrManager
from app.config import Settings
from app.jobs import JobManager

WHISPER_SIZES = {"tiny", "base", "small", "medium", "large-v3", "large-v3-turbo", "distil-large-v3"}
LOCAL_MODEL_IDS = {"sensevoice", "paraformer", "streaming-zipformer", "zipformer-en"}


def test_defaults_follow_env(settings: Settings, store):
    effective = runtime_settings.resolve(settings, store)
    assert effective.asr_provider == settings.asr_provider
    assert effective.asr_model == settings.asr_model
    assert effective.openai_base_url == settings.openai_base_url
    assert effective.translate_provider == settings.translate_provider
    assert runtime_settings.load_overrides(store) == {}


def test_saved_provider_takes_effect_immediately(settings: Settings, store):
    runtime_settings.save_overrides(store, {"provider": "local", "model": "medium"})
    effective = runtime_settings.resolve(settings, store)
    assert effective.asr_provider == "local"
    assert effective.asr_model == "medium"

    assert settings.asr_provider == "none"
    assert settings.asr_model == "sensevoice"


def test_engine_switch_is_visible_to_the_same_manager(settings: Settings, store, fake_bili):

    jobs = JobManager(store, max_workers=1)
    manager = AsrManager(settings, fake_bili, store, jobs)
    try:
        assert manager.effective_settings().asr_provider == "none"
        runtime_settings.save_overrides(store, {"provider": "openai", "openai": {"apiKey": "sk-abcdefghijkl"}})
        refreshed = manager.effective_settings()
        assert refreshed.asr_provider == "openai"
        assert refreshed.openai_api_key == "sk-abcdefghijkl"
    finally:
        jobs.shutdown()


def test_invalid_provider_rejected(store):
    with pytest.raises(ValueError):
        runtime_settings.save_overrides(store, {"provider": "whisper"})

    with pytest.raises(ValueError):
        runtime_settings.save_overrides(store, {"translate": {"provider": "baidu"}})
    with pytest.raises(ValueError):
        runtime_settings.save_overrides(store, {"translate": {"provider": "tencent"}})
    assert runtime_settings.load_overrides(store) == {}
    for pid in ("microsoft", "volc", "google"):
        runtime_settings.save_overrides(store, {"translate": {"provider": pid}})
        assert runtime_settings.load_overrides(store)["translate"]["provider"] == pid


def test_partial_update_keeps_other_fields_and_deep_merges(settings: Settings, store):
    runtime_settings.save_overrides(
        store,
        {
            "provider": "openai",
            "device": "cpu",
            "openai": {"baseUrl": "https://gw.example.com/v1", "apiKey": "sk-live-abcdefgh1234"},
            "translate": {"provider": "openai", "model": "gpt-4o-mini"},
        },
    )
    runtime_settings.save_overrides(
        store, {"openai": {"model": "whisper-large-v3"}, "translate": {"apiBase": "https://gw.example.com/v1"}}
    )
    effective = runtime_settings.resolve(settings, store)
    assert effective.asr_provider == "openai"
    assert effective.asr_device == "cpu"
    assert effective.openai_base_url == "https://gw.example.com/v1"
    assert effective.openai_api_key == "sk-live-abcdefgh1234"
    assert effective.openai_asr_model == "whisper-large-v3"
    assert effective.translate_provider == "openai"
    assert effective.translate_model == "gpt-4o-mini"
    assert effective.translate_api_base == "https://gw.example.com/v1"


def test_unknown_keys_ignored_and_junk_store_data_ignored(settings: Settings, store):
    runtime_settings.save_overrides(store, {"provider": "local", "nonsense": 1, "openai": {"wat": "x"}})
    assert runtime_settings.load_overrides(store) == {"provider": "local"}
    store.set(runtime_settings.OVERRIDE_KEY, {"provider": "bogus", "model": "  ", "xfyun": {"apiKey": ""}})
    assert runtime_settings.load_overrides(store) == {}
    assert runtime_settings.resolve(settings, store).asr_provider == settings.asr_provider


def test_null_resets_to_env_default(settings: Settings, store):
    runtime_settings.save_overrides(store, {"provider": "local", "model": "large-v3"})
    runtime_settings.save_overrides(store, {"provider": None, "model": ""})
    assert store.get(runtime_settings.OVERRIDE_KEY) is None
    effective = runtime_settings.resolve(settings, store)
    assert effective.asr_provider == settings.asr_provider
    assert effective.asr_model == settings.asr_model


def test_secrets_are_masked_and_round_trip_keeps_them(settings: Settings, store):
    runtime_settings.save_overrides(
        store,
        {
            "openai": {"apiKey": "sk-abcdefghijklmnop"},
            "xfyun": {"apiKey": "1234567890abcdef", "apiSecret": "xfyun-secret-abcdefghijklmnop"},
        },
    )
    described = runtime_settings.describe(settings, store)
    assert described["openai"]["hasKey"] is True
    assert described["openai"]["apiKey"] != "sk-abcdefghijklmnop"
    assert described["openai"]["apiKey"].startswith("sk-")
    assert "abcdefghijklmnop" not in described["openai"]["apiKey"]
    assert described["xfyun"]["hasCredentials"] is True
    assert "1234567890abcdef" not in json.dumps(described, ensure_ascii=False)
    assert "xfyun-secret-abcdefghijklmnop" not in json.dumps(described, ensure_ascii=False)

    runtime_settings.save_overrides(store, {"openai": {"apiKey": described["openai"]["apiKey"]}})
    assert runtime_settings.resolve(settings, store).openai_api_key == "sk-abcdefghijklmnop"

    runtime_settings.save_overrides(store, {"openai": {"apiKey": ""}})
    assert runtime_settings.resolve(settings, store).openai_api_key == "sk-abcdefghijklmnop"

    runtime_settings.save_overrides(store, {"openai": {"apiKey": None}})
    assert runtime_settings.resolve(settings, store).openai_api_key == ""
    assert runtime_settings.describe(settings, store)["openai"]["hasKey"] is False


def test_mask_helper():
    assert runtime_settings.mask("") == ""
    assert runtime_settings.mask(None) == ""
    assert runtime_settings.mask("short") == "已配置"
    masked = runtime_settings.mask("sk-abcdefgh1234")
    assert masked.startswith("sk-") and masked.endswith("1234")


def test_xfyun_models_never_contain_whisper_sizes(settings: Settings):
    described = runtime_settings.describe(settings)
    xfyun_ids = {item["id"] for item in described["models"]["xfyun"]}
    assert xfyun_ids == {"iat"}
    assert not xfyun_ids & WHISPER_SIZES
    local_ids = {item["id"] for item in described["models"]["local"]}
    assert local_ids == LOCAL_MODEL_IDS
    assert not local_ids & WHISPER_SIZES
    assert described["models"]["volc"][0]["id"] == "bigmodel"
    assert described["models"]["openai"][0]["id"] == "whisper-1"
    assert "tiny" in described["notes"]["xfyun"]

    assert described["localModels"] == [item["id"] for item in described["models"]["local"]]


def test_probe_reports_local_conditions(settings: Settings, store):
    disabled = runtime_settings.probe(settings, store, "none")
    assert disabled == {"provider": "none", "available": False, "reason": "ASR 未启用", "model": ""}
    with pytest.raises(ValueError):
        runtime_settings.probe(settings, store, "whisper")
    runtime_settings.save_overrides(store, {"openai": {"apiKey": "sk-abcdefghijkl"}})
    info = runtime_settings.probe(settings, store, "openai")
    assert info["provider"] == "openai"
    assert info["available"] is True
    assert info["model"] == "whisper-1"


async def test_get_settings_exposes_asr_contract(api: httpx.AsyncClient):
    asr = (await api.get("/api/settings")).json()["asr"]
    for key in (
        "provider",
        "activeProvider",
        "model",
        "device",
        "computeType",
        "language",
        "allowPrivateAiEndpoints",
        "xfyun",
        "openai",
        "translate",
        "timeouts",
        "retryPolicy",
        "providers",
        "models",
        "notes",
    ):
        assert key in asr
    assert {"appId", "apiKey", "apiSecret", "host", "hasCredentials"} <= set(asr["xfyun"])
    assert {"baseUrl", "apiKey", "model", "chatModel", "timeout", "hasKey"} <= set(asr["openai"])
    assert {"provider", "model", "apiBase", "hasKey", "timeout", "options"} <= set(asr["translate"])
    assert asr["timeouts"] == {"openai": asr["openai"]["timeout"], "translate": asr["translate"]["timeout"]}
    assert asr["allowPrivateAiEndpoints"] is False
    assert asr["retryPolicy"]["asrAutomaticRetry"] is False
    assert asr["retryPolicy"]["summaryAutomaticRetry"] is False
    assert asr["retryPolicy"]["translationBatchAttempts"] == 2
    assert asr["retryPolicy"]["failedSummaryKeepsSubtitles"] is True
    engine_ids = [item["id"] for item in asr["providers"]]
    for expected in ("xfyun", "local", "openai", "volc", "gemini", "elevenlabs", "tencent", "soniox"):
        assert expected in engine_ids
    assert engine_ids[-1] == "none"
    assert all(
        {"id", "label", "desc", "kind", "available", "reason", "credentials"} <= set(item) for item in asr["providers"]
    )
    assert {"local", "xfyun", "openai", "volc", "gemini"} <= set(asr["models"])

    assert asr["languages"] and asr["localModels"] and asr["translateTargets"]


def test_describe_reports_private_ai_endpoint_environment_setting(settings: Settings):
    settings.allow_private_ai_endpoints = True
    assert runtime_settings.describe(settings)["allowPrivateAiEndpoints"] is True


async def test_post_settings_asr_roundtrip(api: httpx.AsyncClient):
    payload = {
        "provider": "openai",
        "model": "whisper-1",
        "device": "cuda",
        "computeType": "float16",
        "language": "zh",
        "openai": {
            "baseUrl": "https://gw.example.com/v1",
            "apiKey": "sk-abcdefghijkl",
            "model": "whisper-1",
            "chatModel": "gpt-4o-mini",
            "timeout": 120,
        },
        "translate": {
            "provider": "openai",
            "model": "gpt-4o-mini",
            "apiBase": "https://gw.example.com/v1",
            "timeout": 45,
        },
    }
    saved = await api.post("/api/settings/asr", json=payload)
    assert saved.status_code == 200
    body = saved.json()
    assert body["provider"] == "openai"
    assert body["model"] == "whisper-1"
    assert body["device"] == "cuda"
    assert body["computeType"] == "float16"
    assert body["language"] == "zh"
    assert body["openai"]["apiKey"] != "sk-abcdefghijkl"
    assert body["openai"]["hasKey"] is True
    assert body["openai"]["timeout"] == 120
    assert body["translate"]["provider"] == "openai"
    assert body["translate"]["timeout"] == 45
    assert body["translate"]["apiBase"] == "https://gw.example.com/v1"

    again = (await api.get("/api/settings")).json()["asr"]
    assert {k: again[k] for k in ("provider", "model", "device", "computeType", "language")} == {
        "provider": "openai",
        "model": "whisper-1",
        "device": "cuda",
        "computeType": "float16",
        "language": "zh",
    }
    assert again["openai"] == body["openai"]
    assert again["translate"] == body["translate"]


async def test_post_settings_asr_rejects_unknown_provider(api: httpx.AsyncClient):
    response = await api.post("/api/settings/asr", json={"provider": "whisper"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_request"
    asr = (await api.get("/api/settings")).json()["asr"]
    assert asr["provider"] == "none"


async def test_post_settings_asr_test_endpoint(api: httpx.AsyncClient):
    disabled = (await api.post("/api/settings/asr/test", json={"provider": "none"})).json()
    assert disabled["provider"] == "none"
    assert disabled["available"] is False

    await api.post("/api/settings/asr", json={"openai": {"apiKey": "sk-abcdefghijkl"}})
    info = (await api.post("/api/settings/asr/test", json={"provider": "openai"})).json()
    assert info["provider"] == "openai"
    assert info["available"] is True

    await api.post("/api/settings/asr", json={"provider": "openai"})
    current = (await api.post("/api/settings/asr/test", json={})).json()
    assert current["provider"] == "openai"
    assert current["available"] is True


async def test_health_reflects_saved_provider(api: httpx.AsyncClient):
    assert (await api.get("/api/health")).json()["asr"]["provider"] == "none"
    await api.post("/api/settings/asr", json={"provider": "openai", "openai": {"apiKey": "sk-abcdefghijkl"}})
    asr = (await api.get("/api/health")).json()["asr"]
    assert asr["provider"] == "openai"
    assert asr["available"] is True


class _StubAsr:
    def __init__(self):
        self.payloads: list[dict] = []

    def start(self, payload):
        self.payloads.append(payload)
        return {
            "id": "job-1",
            "kind": "asr",
            "status": "queued",
            "stage": "",
            "message": "",
            "progress": 0.0,
            "payload": payload,
            "result": {},
            "error": None,
            "created_at": 0.0,
            "updated_at": 0.0,
        }


async def test_create_job_uses_saved_provider(api: httpx.AsyncClient, app):
    stub = _StubAsr()
    app.state.asr = stub

    disabled = await api.post("/api/asr/jobs", json={"bvid": "BV1xx411c7mD", "cid": 7})
    assert disabled.status_code == 400
    assert disabled.json()["error"]["code"] == "asr_disabled"

    await api.post("/api/settings/asr", json={"provider": "xfyun"})
    created = await api.post("/api/asr/jobs", json={"bvid": "BV1xx411c7mD", "cid": 7})
    assert created.status_code == 200
    assert created.json()["id"] == "job-1"
    assert stub.payloads and stub.payloads[-1]["cid"] == 7


async def test_create_url_job_validates_source(api: httpx.AsyncClient, app, monkeypatch):
    stub = _StubAsr()
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    app.state.asr = stub
    await api.post("/api/settings/asr", json={"provider": "xfyun"})
    accepted = await api.post(
        "/api/asr/jobs",
        json={"source": "url", "url": "https://cn-hn-cc-01-01.bilivideo.com/audio.m4s", "title": "url"},
    )
    assert accepted.status_code == 200
    assert stub.payloads[-1]["source"] == "url"
    rejected = await api.post("/api/asr/jobs", json={"source": "url", "url": "http://127.0.0.1:8000/audio.mp3"})
    assert rejected.status_code == 400
    assert rejected.json()["error"]["code"] == "bad_url"
