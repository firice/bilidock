from __future__ import annotations

import json
import socket
from types import SimpleNamespace

from app.asr import llm, translate_providers
from app.asr.urls import normalize_openai_base_url
from app.routers import asr_api
from app.routers.asr_api import _trim


def _settings(**kw):
    base = {
        "translate_provider": "bilibili",
        "translate_api_base": "",
        "translate_api_key": "",
        "translate_model": "",
        "translate_timeout": 30.0,
        "openai_base_url": "https://api.openai.com/v1",
        "openai_api_key": "",
        "openai_chat_model": "gpt-4o-mini",
        "openai_timeout": 30.0,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_params_and_note():
    assert llm._params_of("Index-Translate-35B-A3B") == 35.0
    assert llm._params_of("Index-Translate-2B") == 2.0
    assert llm._params_of("no-size-here") == 0.0
    assert "旗舰" in llm._note_of(35)


def test_models_from_payload_filters_and_sorts():
    payload = {
        "object": "list",
        "data": [
            {"id": "Index-Echo-S2ST-2B", "capabilities": {}},
            {"id": "Index-Translate-9B", "capabilities": {}},
            {"id": "Index-Translate-35B-A3B", "capabilities": {}},
            {"id": "Index-Translate-2B", "capabilities": {}},
        ],
    }
    models = llm._models_from_payload(payload)
    assert [m["id"] for m in models] == [
        "Index-Translate-2B",
        "Index-Translate-9B",
        "Index-Translate-35B-A3B",
    ]
    assert models[-1]["params"] == 35.0


def test_models_from_payload_keeps_all_when_nothing_matches():
    payload = {"data": [{"id": "Brand-New-Model-7B"}]}
    models = llm._models_from_payload(payload)
    assert [m["id"] for m in models] == ["Brand-New-Model-7B"]


def test_models_from_payload_can_keep_non_translation_models():
    payload = {"data": [{"id": "chat-model"}, {"id": "Index-Translate-2B"}]}
    models = llm._models_from_payload(payload, only_translated=False)
    assert {m["id"] for m in models} == {"chat-model", "Index-Translate-2B"}


def test_normalize_openai_base_url_adds_v1_once():
    assert normalize_openai_base_url("https://api.example.com") == "https://api.example.com/v1"
    assert normalize_openai_base_url("https://api.example.com/v1/") == "https://api.example.com/v1"
    assert normalize_openai_base_url("https://api.example.com/api/paas/v4") == "https://api.example.com/api/paas/v4"


def test_index_provider_ignores_stale_openai_translation_base():
    settings = _settings(translate_provider="bilibili", translate_api_base="https://old.example.com/v1")
    assert llm._base_of(settings) == llm.INDEX_BASE


def test_openai_translation_provider_uses_its_own_base():
    settings = _settings(translate_provider="openai", translate_api_base="https://translate.example.com")
    assert llm._base_of(settings) == "https://translate.example.com/v1"


def test_new_upstream_model_is_used_automatically():
    payload = {"data": [{"id": "Index-Translate-4B"}, {"id": "Index-Translate-35B-A3B"}]}
    models = llm._models_from_payload(payload)
    chosen, _reason = llm.pick_model(models, chars=100, items=2)
    assert chosen == "Index-Translate-4B"


def test_pick_model_tiers():
    models = llm._models_from_payload(
        {
            "data": [
                {"id": "Index-Translate-2B"},
                {"id": "Index-Translate-9B"},
                {"id": "Index-Translate-35B-A3B"},
            ]
        }
    )
    assert llm.pick_model(models, chars=100, items=3)[0] == "Index-Translate-2B"
    assert llm.pick_model(models, chars=3000, items=20)[0] == "Index-Translate-9B"
    assert llm.pick_model(models, chars=12000, items=30)[0].endswith("35B-A3B")
    assert llm.pick_model([], chars=1, items=1)[0] == ""


def test_extract_json_tolerates_trailing_comma():
    assert llm._extract_json('["a", "b",]') == ["a", "b"]
    assert llm._extract_json('{"a": 1,}') == {"a": 1}


def test_strip_think():
    assert llm.strip_think("<think>hmm</think>译文") == "译文"
    assert llm.strip_think("  <think>xxx</think>  hello ") == "hello"
    assert llm.strip_think("plain") == "plain"


async def test_summary_fallback_does_not_reuse_translation_model(monkeypatch):
    settings = _settings(translate_model="Index-Translate-35B-A3B")
    calls = {}

    async def fake_index_chat(settings, prompt, *, model=None, prefer_translation_model=True, **kwargs):
        calls["model"] = model
        calls["prefer_translation_model"] = prefer_translation_model
        return "response", "Index-Translate-2B"

    monkeypatch.setattr(llm, "index_chat", fake_index_chat)
    used = []
    response = await llm.chat(
        settings,
        [{"role": "user", "content": "summarize"}],
        model="gpt-4o-mini",
        on_model=used.append,
    )

    assert response == "response"
    assert calls["model"] is None
    assert calls["prefer_translation_model"] is False
    assert used == ["Index-Translate-2B"]


async def test_summary_uses_main_openai_config_when_translation_key_is_present(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    settings = _settings(
        translate_provider="openai",
        translate_api_base="https://translate.example.com/v1",
        translate_api_key="translate-key",
        translate_model="translation-model",
        openai_chat_model="summary-model",
        openai_api_key="summary-key",
        openai_base_url="https://summary.example.com/v1",
    )
    calls = {}

    class Response:
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"message": {"content": "ok"}}]}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, *, headers, json):
            calls.update(url=url, headers=headers, payload=json)
            return Response()

    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: Client())
    used = []
    response = await llm.chat(
        settings,
        [{"role": "user", "content": "summarize"}],
        model=settings.openai_chat_model,
        on_model=used.append,
    )

    assert response == "ok"
    assert calls["url"] == "https://summary.example.com/v1/chat/completions"
    assert calls["headers"]["Authorization"] == "Bearer summary-key"
    assert calls["payload"]["model"] == "summary-model"
    assert calls["payload"]["model"] != settings.translate_model
    assert used == ["summary-model"]


async def test_summary_and_chat_fall_back_to_translation_openai_config_when_main_key_is_missing(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    settings = _settings(
        translate_provider="openai",
        translate_api_base="https://translate.example.com/v1",
        translate_api_key="translate-key",
        translate_model="translation-model",
        openai_chat_model="summary-model",
        openai_api_key="",
        openai_base_url="https://summary.example.com/v1",
    )
    calls = []

    class Response:
        status_code = 200
        text = ""

        def json(self):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps({"summary": "summary", "key_points": ["point"], "chapters": []})
                        }
                    }
                ]
            }

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, *, headers, json):
            calls.append({"url": url, "headers": headers, "payload": json})
            return Response()

    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: Client())
    result = await llm.summarize(
        settings,
        [llm.Segment(start=0, end=1, text="content")],
    )

    assert result["summary"] == "summary"
    assert calls[0]["url"] == "https://translate.example.com/v1/chat/completions"
    assert calls[0]["headers"]["Authorization"] == "Bearer translate-key"
    assert calls[0]["payload"]["model"] == "summary-model"

    chat_response = await llm.chat(settings, [{"role": "user", "content": "chat"}])
    assert chat_response == json.dumps({"summary": "summary", "key_points": ["point"], "chapters": []})
    assert calls[1]["url"] == calls[0]["url"]
    assert calls[1]["headers"]["Authorization"] == calls[0]["headers"]["Authorization"]
    assert calls[1]["payload"]["model"] == "translation-model"


async def test_openai_translation_requires_independent_model():
    settings = _settings(translate_provider="openai", translate_model="")
    try:
        await llm.translate_segments(settings, [llm.Segment(start=0, end=1, text="source")], "zh")
    except llm.LlmError as exc:
        assert str(exc) == "未配置翻译模型 ID"
    else:
        raise AssertionError("OpenAI translation must not reuse the summary model")


async def test_translation_uses_dedicated_openai_config_when_summary_key_exists(monkeypatch):
    settings = _settings(
        translate_provider="openai",
        openai_api_key="summary-key",
        openai_base_url="https://summary.example.com/v1",
        openai_chat_model="summary-model",
        translate_api_key="translation-key",
        translate_api_base="https://translate.example.com/v1",
        translate_model="translation-model",
    )
    calls = {}

    async def fake_chat(settings, messages, **kwargs):
        calls.update(kwargs)
        return json.dumps(["译文"])

    monkeypatch.setattr(llm, "chat", fake_chat)
    segments = [llm.Segment(start=0, end=1, text="source")]
    translated = await llm.translate_segments(settings, segments, "zh")

    assert translated[0].text == "译文"
    assert calls["model"] == "translation-model"
    assert calls["use_translation_config"] is True


async def test_translation_openai_config_does_not_fall_back_to_main_key(monkeypatch):
    settings = _settings(
        translate_provider="openai",
        openai_api_key="summary-key",
        openai_base_url="https://summary.example.com/v1",
        translate_api_key="",
        translate_api_base="",
        translate_model="translation-model",
    )
    calls = {}

    class Response:
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"message": {"content": json.dumps(["译文"])}}]}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, *, headers, json):
            calls.update(url=url, headers=headers, payload=json)
            return Response()

    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **_kwargs: Client())
    translated = await llm.translate_segments(
        settings,
        [llm.Segment(start=0, end=1, text="source")],
        "zh",
    )

    assert translated[0].text == "source"
    assert calls == {}


async def test_summary_reports_selected_model_when_request_fails(monkeypatch):
    async def fake_chat(settings, messages, *, on_model=None, **_kwargs):
        if on_model:
            on_model("summary-model")
        raise llm.LlmError("request failed")

    monkeypatch.setattr(llm, "chat", fake_chat)
    used = []
    try:
        await llm.summarize(
            _settings(),
            [llm.Segment(start=0, end=1, text="content")],
            on_model=used.append,
        )
    except llm.LlmError as exc:
        assert str(exc) == "request failed"
    else:
        raise AssertionError("Expected summary request to fail")

    assert used == ["summary-model"]


def test_build_translate_prompt_targets_language():
    prompt = llm.build_translate_prompt("你好", "en")
    assert "英语" in prompt and "你好" in prompt


async def test_translate_batch_index_success(monkeypatch):
    calls = {}

    async def fake_index_chat(settings, prompt, *, model=None, max_tokens=2048, temperature=0.0):
        calls["model"] = model
        return json.dumps(["one", "two"]), model or "Index-Translate-2B"

    monkeypatch.setattr(llm, "index_chat", fake_index_chat)
    texts, used, failed = await llm._translate_batch_index(_settings(), ["a", "b"], "en")
    assert texts == ["one", "two"]
    assert failed == 0
    assert used


async def test_translate_batch_index_retries_then_per_item(monkeypatch):
    state = {"n": 0}

    async def fake_index_chat(settings, prompt, *, model=None, max_tokens=2048, temperature=0.0):
        state["n"] += 1
        if state["n"] <= 2:
            return json.dumps(["only-one"]), "m"
        return "single-" + prompt[-3:], "m"

    monkeypatch.setattr(llm, "index_chat", fake_index_chat)
    texts, _used, failed = await llm._translate_batch_index(_settings(), ["a", "b"], "en")
    assert failed == 0
    assert all(t.startswith("single-") for t in texts)


async def test_translate_batch_index_keeps_original_on_failure(monkeypatch):
    async def always_fail(settings, prompt, *, model=None, max_tokens=2048, temperature=0.0):
        raise llm.LlmError("boom")

    monkeypatch.setattr(llm, "index_chat", always_fail)
    texts, _used, failed = await llm._translate_batch_index(_settings(), ["原文"], "en")
    assert texts == ["原文"]
    assert failed == 1


async def test_translate_segments_index_mode(monkeypatch):
    async def fake_batch(settings, texts, target, *, model=""):
        return [t.upper() for t in texts], "Index-Translate-2B", 0

    monkeypatch.setattr(llm, "_translate_batch_index", fake_batch)
    segments = [llm.Segment(start=0, end=1, text="hi"), llm.Segment(start=1, end=2, text="yo")]
    out = await llm.translate_segments(_settings(), segments, "en")
    assert [s.text for s in out] == ["HI", "YO"]


async def test_direct_provider_uses_configured_timeout(monkeypatch):
    settings = _settings(translate_provider="microsoft", translate_timeout=42.0)
    calls = {}

    class Client:
        def __init__(self, timeout):
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    async def fake_translate(client, provider, texts, source, target, *, timeout, **_kwargs):
        calls.update(provider=provider, client_timeout=client.timeout, request_timeout=timeout)
        return ["translated"]

    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: Client(**kwargs))
    monkeypatch.setattr(translate_providers, "translate", fake_translate)
    out = await llm.translate_segments(settings, [llm.Segment(start=0, end=1, text="source")], "en")

    assert out[0].text == "translated"
    assert calls["provider"] == "microsoft"
    assert calls["request_timeout"] is calls["client_timeout"]
    assert calls["request_timeout"].connect == 15.0
    assert calls["request_timeout"].read == 42.0


async def test_translate_segments_openai_provider_requires_key(monkeypatch):
    settings = _settings(translate_provider="openai", openai_api_key="", translate_model="translation-model")

    async def fake_chat(*args, **kwargs):
        raise llm.LlmError("未配置")

    monkeypatch.setattr(llm, "chat", fake_chat)
    segments = [llm.Segment(start=0, end=1, text="hi")]
    out = await llm.translate_segments(settings, segments, "en")
    assert [s.text for s in out] == ["hi"]


async def test_translate_models_endpoint(app, api, monkeypatch):
    async def fake_listing(settings, *, force=False):
        return {
            "models": [
                {"id": "Index-Translate-2B", "params": 2.0, "note": "2B · 轻量极速"},
                {"id": "Index-Translate-9B", "params": 9.0, "note": "9B · 均衡"},
                {"id": "Index-Translate-35B-A3B", "params": 35.0, "note": "35B · 旗舰"},
            ],
            "live": True,
            "error": "",
        }

    monkeypatch.setattr(llm, "list_index_models", fake_listing)
    resp = await api.get("/api/asr/translate/models")
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "bilibili"
    assert body["live"] is True
    assert [m["id"] for m in body["models"]][-1] == "Index-Translate-35B-A3B"
    assert body["auto"]["model"]
    assert "auto" in body["selected"]


async def test_openai_translate_models_endpoint_uses_translation_model(api, monkeypatch):
    settings = _settings(
        translate_provider="openai",
        translate_api_base="https://translate.example.com/v1",
        translate_model="translation-model",
        openai_chat_model="summary-model",
    )
    monkeypatch.setattr(asr_api, "_settings", lambda _request: settings)

    response = await api.get("/api/asr/translate/models")

    assert response.status_code == 200
    body = response.json()
    assert body["base"] == "https://translate.example.com/v1"
    assert [model["id"] for model in body["models"]] == ["translation-model"]
    assert body["selected"] == "translation-model"
    assert body["models"][0]["id"] != settings.openai_chat_model


async def test_list_openai_models_uses_normalized_url_and_bearer(monkeypatch):
    calls = {}
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    class Response:
        status_code = 200

        def json(self):
            return {"data": [{"id": "provider/chat-model"}, {"id": "whisper-1"}]}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, headers):
            calls.update(url=url, headers=headers)
            return Response()

    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **_kwargs: Client())
    listing = await llm.list_openai_models(
        _settings(openai_base_url="https://gateway.example.com"),
        force=True,
        api_key="sk-test",
    )
    assert calls["url"] == "https://gateway.example.com/v1/models"
    assert calls["headers"]["Authorization"] == "Bearer sk-test"
    assert [item["id"] for item in listing["models"]] == ["provider/chat-model", "whisper-1"]


async def test_openai_model_cache_is_scoped_to_api_key(monkeypatch):
    calls = []
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )

    class Response:
        status_code = 200

        def __init__(self, token):
            self.token = token

        def json(self):
            return {"data": [{"id": f"model-for-{self.token}"}]}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, *, headers):
            token = headers["Authorization"].removeprefix("Bearer ")
            calls.append(token)
            return Response(token)

    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **_kwargs: Client())
    first = await llm.list_openai_models(_settings(), force=True, base_url="https://cache.example.com", api_key="key-a")
    second = await llm.list_openai_models(
        _settings(), force=False, base_url="https://cache.example.com", api_key="key-b"
    )

    assert calls == ["key-a", "key-b"]
    assert first["models"][0]["id"] == "model-for-key-a"
    assert second["models"][0]["id"] == "model-for-key-b"


async def test_openai_models_route_accepts_unsaved_credentials(app, api, monkeypatch):
    calls = {}

    async def fake_listing(settings, *, force=False, base_url=None, api_key=None):
        calls.update(force=force, base_url=base_url, api_key=api_key)
        return {"models": [{"id": "remote-model"}], "live": True, "error": ""}

    monkeypatch.setattr(llm, "list_openai_models", fake_listing)
    response = await api.post(
        "/api/asr/openai/models", json={"baseUrl": "https://gateway.example.com", "apiKey": "sk-unsaved"}
    )
    assert response.status_code == 200
    assert calls == {"force": True, "base_url": "https://gateway.example.com", "api_key": "sk-unsaved"}
    assert response.json()["base"] == "https://gateway.example.com/v1"


def test_trim_keeps_summary_but_removes_segments():
    trimmed = _trim(
        {
            "id": "job",
            "kind": "asr",
            "status": "done",
            "result": {
                "segments": [{"text": "full"}],
                "summary": {"summary": "short", "key_points": ["point"], "chapters": [{"time": 1, "title": "intro"}]},
            },
        }
    )
    assert "segments" not in trimmed["result"]
    assert trimmed["result"]["summary"]["key_points"] == ["point"]
    assert trimmed["result"]["hasSummary"] is True
    assert trimmed["result"]["hasSegments"] is True


def test_trim_reports_missing_summary_and_segments():
    trimmed = _trim({"id": "job", "kind": "asr", "status": "queued", "result": {}})
    assert trimmed["result"] == {"hasSummary": False, "hasSegments": False}
