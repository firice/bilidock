from __future__ import annotations

import socket

import pytest

from app.asr import engine as asr_engine
from app.asr import llm, translate_providers
from app.asr.urls import validate_openai_base_url
from app.config import Settings
from app.url_security import UnsafeUrl


@pytest.mark.asyncio
async def test_host_docker_internal_requires_explicit_private_endpoint_opt_in(monkeypatch):
    def resolve_to_docker_gateway(_host, port, *, type):
        return [(socket.AF_INET, type, 6, "", ("192.168.65.2", port))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve_to_docker_gateway)
    endpoint = "http://host.docker.internal:8000/v1"

    with pytest.raises(UnsafeUrl, match="本地或保留"):
        await validate_openai_base_url(endpoint)

    assert await validate_openai_base_url(endpoint, allow_private=True) == endpoint

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda _host, port, *, type: [(socket.AF_INET, type, 6, "", ("93.184.216.34", port))],
    )
    with pytest.raises(UnsafeUrl, match="公网 OpenAI 兼容接口必须使用 HTTPS"):
        await validate_openai_base_url(endpoint, allow_private=True)
    assert await validate_openai_base_url(endpoint.replace("http://", "https://"), allow_private=True)


def test_openai_asr_accepts_private_http_only_after_opt_in(monkeypatch, tmp_path):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda _host, port, *, type: [(socket.AF_INET, type, 6, "", ("192.168.65.2", port))],
    )
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        openai_base_url="http://host.docker.internal:8000/v1",
        openai_api_key="test-key",
    )
    denied = asr_engine.OpenAICompatibleTranscriber(settings)
    assert denied.is_available() == (False, "禁止访问本地或保留网络地址")

    settings.allow_private_ai_endpoints = True
    allowed = asr_engine.OpenAICompatibleTranscriber(settings)
    assert allowed.is_available() == (True, "")


@pytest.mark.asyncio
async def test_openai_model_listing_uses_private_endpoint_opt_in(monkeypatch, tmp_path):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda _host, port, *, type: [(socket.AF_INET, type, 6, "", ("192.168.65.2", port))],
    )
    calls = []

    class Response:
        status_code = 200

        def json(self):
            return {"data": [{"id": "private-model"}]}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, *, headers):
            calls.append((url, headers))
            return Response()

    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **_kwargs: Client())
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        openai_base_url="http://host.docker.internal:8000/v1",
        allow_private_ai_endpoints=True,
    )

    listing = await llm.list_openai_models(settings, force=True)
    assert listing["live"] is True
    assert listing["models"][0]["id"] == "private-model"
    assert calls[0][0] == "http://host.docker.internal:8000/v1/models"


@pytest.mark.asyncio
async def test_openai_chat_accepts_private_http_endpoint_opt_in(monkeypatch, tmp_path):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda _host, port, *, type: [(socket.AF_INET, type, 6, "", ("192.168.65.2", port))],
    )
    calls = []

    class Response:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "ok"}}]}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, **_kwargs):
            calls.append(url)
            return Response()

    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **_kwargs: Client())
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        openai_base_url="http://host.docker.internal:8000/v1",
        openai_api_key="test-key",
        allow_private_ai_endpoints=True,
    )

    assert await llm.chat(settings, [{"role": "user", "content": "hello"}]) == "ok"
    assert calls == ["http://host.docker.internal:8000/v1/chat/completions"]


@pytest.mark.asyncio
async def test_openai_chat_and_translation_reject_public_http_with_private_opt_in(monkeypatch, tmp_path):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda _host, port, *, type: [(socket.AF_INET, type, 6, "", ("93.184.216.34", port))],
    )
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        openai_base_url="http://api.example.test/v1",
        openai_api_key="test-key",
        allow_private_ai_endpoints=True,
    )

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            raise AssertionError("public HTTP request must be rejected before sending")

    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **_kwargs: Client())
    with pytest.raises(llm.LlmError, match="公网 OpenAI 兼容接口必须使用 HTTPS"):
        await llm.chat(settings, [{"role": "user", "content": "hello"}])

    with pytest.raises(translate_providers.ProviderError, match="公网 OpenAI 兼容接口必须使用 HTTPS"):
        await translate_providers._translate_all(
            Client(),
            "openai",
            ["hello"],
            "zh",
            "en",
            api_base="http://api.example.test/v1",
            allow_private=True,
        )


def test_private_ai_endpoint_setting_is_read_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("BILIDOCK_ALLOW_PRIVATE_AI_ENDPOINTS", "true")
    monkeypatch.setenv("BILIDOCK_TRUST_PROXY_HEADERS", "true")
    settings = Settings(_env_file=None, data_dir=tmp_path)
    assert settings.allow_private_ai_endpoints is True
    assert settings.trust_proxy_headers is True
