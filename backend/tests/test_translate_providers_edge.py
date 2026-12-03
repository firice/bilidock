from __future__ import annotations

import json

import httpx
import pytest

from app.asr import translate_providers as tp


def make_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_openai_without_base_url_raises_instead_of_hitting_bilibili():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("不该发出请求")

    async with make_client(handler) as client:
        with pytest.raises(tp.ProviderError) as exc:
            await tp.translate(client, "openai", ["你好"], "zh", "en", api_base="")
    assert "接口地址" in str(exc.value)


async def test_bilibili_truncated_translation_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = {"choices": [{"message": {"content": "["}, "finish_reason": "length"}]}
        return httpx.Response(200, text=json.dumps(payload))

    async with make_client(handler) as client:
        with pytest.raises(tp.ProviderError) as exc:
            await tp.translate(client, "bilibili", ["你好"], "zh", "en")
    assert "截断" in str(exc.value)


async def test_html_error_page_becomes_provider_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>风控</body></html>")

    async with make_client(handler) as client:
        with pytest.raises(tp.ProviderError):
            await tp.translate(client, "microsoft", ["你好"], "zh", "en")


async def test_thinking_tag_is_stripped():
    def handler(request: httpx.Request) -> httpx.Response:
        content = "<thinking>先想一想</thinking>" + json.dumps(["Hello"], ensure_ascii=False)
        return httpx.Response(200, text=json.dumps({"choices": [{"message": {"content": content}}]}))

    async with make_client(handler) as client:
        out = await tp.translate(client, "bilibili", ["你好"], "zh", "en")
    assert out == ["Hello"]


async def test_volc_partial_failure_keeps_original():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "坏" in body["text"]:
            return httpx.Response(200, text=json.dumps({"base_resp": {"status_code": 1001, "status_message": "坏"}}))
        return httpx.Response(200, text=json.dumps({"translation": "ok", "base_resp": {"status_code": 0}}))

    async with make_client(handler) as client:
        out = await tp.translate(client, "volc", ["好", "坏"], "zh", "en")
    assert out == ["ok", "坏"]


async def test_volc_traditional_uses_zh_hant_code():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["target"] = json.loads(request.content)["target_language"]
        return httpx.Response(200, text=json.dumps({"translation": "這個問題", "base_resp": {"status_code": 0}}))

    async with make_client(handler) as client:
        out = await tp.translate(client, "volc", ["这个问题"], "zh-Hans", "zh-Hant")
    assert seen["target"] == "zh-Hant"
    assert out == ["這個問題"]


async def test_same_language_skips_network():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("同语言不该发请求")

    async with make_client(handler) as client:
        out = await tp.translate(client, "microsoft", ["已经是中文"], "zh", "zh-Hans")
    assert out == ["已经是中文"]


async def test_simplified_to_traditional_is_not_short_circuited():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=json.dumps([{"translations": [{"text": "繁體"}]}]))

    async with make_client(handler) as client:
        out = await tp.translate(client, "microsoft", ["简体"], "zh-Hans", "zh-Hant")
    assert out == ["繁體"]


async def test_google_parses_both_response_shapes():

    async def run(payload):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=json.dumps(payload))

        async with make_client(handler) as client:
            return await tp.translate(client, "google", ["你好"], "auto", "en")

    assert await run([["Hello", "en", None, None, 1]]) == ["Hello"]
    assert await run([[["Hello", "你好", None, None], ["!", None]]]) == ["Hello!"]


async def test_google_network_failure_is_reported_as_unreachable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("blocked", request=request)

    async with make_client(handler) as client:
        with pytest.raises(tp.ProviderError) as exc:
            await tp.translate(client, "google", ["你好"], "zh", "en")
    assert "googleapis.com" in str(exc.value)
