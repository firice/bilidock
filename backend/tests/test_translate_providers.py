from __future__ import annotations

import json

import httpx
import pytest

from app.asr import translate_providers as tp


def make_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_provider_options_cover_keyless_channels():
    options = tp.provider_options()
    ids = [item["id"] for item in options]

    assert ids == ["bilibili", "microsoft", "volc", "google", "openai"]
    needs_key = {item["id"]: item["needsKey"] for item in options}
    assert needs_key == {
        "bilibili": False,
        "microsoft": False,
        "volc": False,
        "google": False,
        "openai": True,
    }


@pytest.mark.parametrize(
    ("provider", "code", "expected"),
    [
        ("microsoft", "zh", "zh-Hans"),
        ("microsoft", "auto", ""),
        ("volc", "zh-Hans", "zh"),
        ("volc", "zh-Hant", "zh-Hant"),
        ("google", "zh-Hant", "zh-TW"),
        ("google", "zh", "zh-CN"),
        ("bilibili", "en", "en"),
    ],
)
def test_language_mapping(provider, code, expected):
    assert tp.language(provider, code) == expected


def test_chunk_text_splits_on_punctuation():
    text = "。".join(["这是一句话"] * 400)
    pieces = tp.chunk_text(text, 500)
    assert len(pieces) > 1
    assert all(len(piece) <= 500 for piece in pieces)
    assert "".join(pieces) == text


def test_chunk_text_keeps_short_text_intact():
    assert tp.chunk_text("只有一句", 100) == ["只有一句"]


async def test_microsoft_batches_and_decodes_html():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        payload = [
            {"detectedLanguage": {"language": "en"}, "translations": [{"text": "你好"}]},
            {"detectedLanguage": {"language": "en"}, "translations": [{"text": "a &lt; b"}]},
        ]
        return httpx.Response(200, text=json.dumps(payload, ensure_ascii=False))

    async with make_client(handler) as client:
        out = await tp.translate(client, "microsoft", ["hello", "x<y"], "auto", "zh-Hans")
    assert out == ["你好", "a < b"]
    assert seen["body"] == ["hello", "x&lt;y"]
    assert "to=zh-Hans" in seen["url"] and "isEnterpriseClient=false" in seen["url"]


async def test_microsoft_rejects_mismatched_length():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=json.dumps([]))

    async with make_client(handler) as client:
        with pytest.raises(tp.ProviderError):
            await tp.translate(client, "microsoft", ["a"], "zh", "en")


async def test_partial_failure_keeps_original_text():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        body = json.loads(request.content)
        if "坏" in body:
            return httpx.Response(200, text=json.dumps([]))
        return httpx.Response(200, text=json.dumps([{"translations": [{"text": "ok"}]} for _ in body]))

    async with make_client(handler) as client:
        out = await tp.translate(client, "microsoft", ["好", "坏"], "zh", "en")
    assert out == ["ok", "坏"]
    assert calls["n"] >= 2


async def test_volc_parses_translation():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["text"] == "你好"
        assert body["target_language"] == "en"
        return httpx.Response(200, text=json.dumps({"translation": "Hello", "base_resp": {"status_code": 0}}))

    async with make_client(handler) as client:
        out = await tp.translate(client, "volc", ["你好"], "zh", "en")
    assert out == ["Hello"]


async def test_volc_raises_on_error_status():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=json.dumps({"base_resp": {"status_code": 1001, "status_message": "坏请求"}}))

    async with make_client(handler) as client:
        with pytest.raises(tp.ProviderError):
            await tp.translate(client, "volc", ["你好"], "zh", "en")


async def test_bilibili_chat_parses_json_array_and_strips_think():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
        content = "thinking先想一想endthinking" + json.dumps(["Hello"], ensure_ascii=False)
        payload = {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
        return httpx.Response(200, text=json.dumps(payload, ensure_ascii=False))

    async with make_client(handler) as client:
        out = await tp.translate(client, "bilibili", ["你好"], "zh", "en")
    assert out == ["Hello"]


async def test_unknown_provider_raises():
    async with make_client(lambda request: httpx.Response(500)) as client:
        with pytest.raises(tp.ProviderError):
            await tp.translate(client, "baidu", ["你好"], "zh", "en")


async def test_network_error_becomes_provider_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout", request=request)

    async with make_client(handler) as client:
        with pytest.raises(tp.ProviderError):
            await tp.translate(client, "microsoft", ["你好"], "zh", "en")


async def test_empty_input_returns_empty():
    async with make_client(lambda request: httpx.Response(500)) as client:
        assert await tp.translate(client, "microsoft", [], "zh", "en") == []
