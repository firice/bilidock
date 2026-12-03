from __future__ import annotations

import json
from types import SimpleNamespace

from app.asr import llm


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


async def test_translate_segments_openai_provider_requires_key(monkeypatch):
    settings = _settings(translate_provider="openai", openai_api_key="")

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
