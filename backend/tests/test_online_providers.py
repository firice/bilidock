from __future__ import annotations

import base64
import hashlib
import json

import httpx
import pytest

from app.asr import online_providers as op

ENGINES = ("volc", "gemini", "elevenlabs", "tencent", "soniox")

CREDS = {
    "volc": {"appId": "app-1", "token": "token-1"},
    "gemini": {"apiKey": "key-1"},
    "elevenlabs": {"apiKey": "key-1"},
    "tencent": {"secretId": "AKIDtest", "secretKey": "secret-1"},
    "soniox": {"apiKey": "key-1"},
}


def use_transport(monkeypatch, handler):

    def factory(timeout: float) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(op, "_open_client", factory)


def test_presets_cover_openai_compatible_gateways():
    ids = [item["id"] for item in op.PRESETS]

    assert ids == ["siliconflow", "dashscope", "zhipu", "openrouter", "groq", "deepseek", "vllm"]
    for item in op.PRESETS:
        assert item["family"] == "openai"
        assert item["baseUrl"].startswith("http")
        assert item["desc"]

        assert "用户自填 Key" in item["keyNote"]
        assert item["models"]
        for model in item["models"]:
            assert model["id"] and model["label"]
    models = {item["id"]: [m["id"] for m in item["models"]] for item in op.PRESETS}
    assert models["siliconflow"] == ["FunAudioLLM/SenseVoiceSmall"]
    assert models["dashscope"] == ["paraformer-v2", "sensevoice-v1"]
    assert "whisper-large-v3-turbo" in models["groq"]
    zhipu = next(item for item in op.PRESETS if item["id"] == "zhipu")
    assert "占位" in zhipu["desc"]


def test_error_str_contains_engine_and_message():
    err = op.AsrProviderError("volc", "缺少 appId")
    assert str(err) == "volc: 缺少 appId"
    assert err.engine == "volc"
    assert err.message == "缺少 appId"


@pytest.mark.parametrize(
    ("mime", "expected"),
    [
        ("audio/mpeg", "mp3"),
        ("audio/mp3", "mp3"),
        ("audio/wav", "wav"),
        ("audio/x-wav", "wav"),
        ("audio/mp4", "m4a"),
        ("application/octet-stream", "mp3"),
    ],
)
def test_audio_format_detection(mime, expected):
    assert op._audio_format(mime) == expected


def test_volc_parses_result_text(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["method"] = request.method
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={"X-Api-Status-Code": "20000000", "X-Api-Message": "OK"},
            json={"result": {"text": "你好世界"}},
        )

    use_transport(monkeypatch, handler)
    text = op.transcribe_online("volc", b"ID3fake", mime="audio/mpeg", creds=CREDS["volc"])

    assert text == "你好世界"
    assert seen["method"] == "POST"
    assert seen["url"] == "https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash"
    assert seen["headers"]["x-api-app-key"] == "app-1"
    assert seen["headers"]["x-api-access-key"] == "token-1"
    assert seen["headers"]["x-api-resource-id"] == "volc.bigasr.auc_turbo"
    assert seen["headers"]["x-api-sequence"] == "-1"
    body = seen["body"]
    assert body["user"] == {"uid": "bilidock"}
    assert body["audio"]["format"] == "mp3"
    assert base64.b64decode(body["audio"]["data"]) == b"ID3fake"
    assert body["request"] == {"model_name": "bigmodel", "enable_itn": True, "enable_punc": True}


def test_volc_falls_back_to_utterances(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["format"] = json.loads(request.content)["audio"]["format"]
        return httpx.Response(
            200,
            headers={"X-Api-Status-Code": "20000000"},
            json={"result": {"utterances": [{"text": "第一句"}, {"text": "第二句"}]}},
        )

    use_transport(monkeypatch, handler)
    text = op.transcribe_online("volc", b"RIFF", mime="audio/wav", creds=CREDS["volc"])
    assert text == "第一句第二句"
    assert seen["format"] == "wav"


def test_volc_raises_on_bad_status_code(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"X-Api-Status-Code": "45000001", "X-Api-Message": "quota exceeded"},
            json={"message": "quota exceeded"},
        )

    use_transport(monkeypatch, handler)
    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online("volc", b"x", mime="audio/mpeg", creds=CREDS["volc"])
    message = str(excinfo.value)
    assert message.startswith("volc: ")
    assert "45000001" in message
    assert "quota exceeded" in message


def test_volc_empty_result_raises(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"X-Api-Status-Code": "20000000"}, json={"result": {}})

    use_transport(monkeypatch, handler)
    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online("volc", b"x", mime="audio/mpeg", creds=CREDS["volc"])
    assert "没有返回文字" in str(excinfo.value)


def test_gemini_parses_candidates(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["key"] = request.url.params.get("key")
        seen["body"] = json.loads(request.content)
        payload = {"candidates": [{"content": {"parts": [{"text": "第一段"}, {"text": "第二段"}]}}]}
        return httpx.Response(200, json=payload)

    use_transport(monkeypatch, handler)
    text = op.transcribe_online(
        "gemini", b"wave-data", mime="audio/wav", creds=CREDS["gemini"], model="gemini-2.5-flash"
    )

    assert text == "第一段第二段"
    assert seen["path"].endswith("models/gemini-2.5-flash:generateContent")
    assert seen["key"] == "key-1"
    parts = seen["body"]["contents"][0]["parts"]
    assert parts[0]["text"] == op.GEMINI_PROMPT
    assert parts[1]["inline_data"] == {
        "mime_type": "audio/wav",
        "data": base64.b64encode(b"wave-data").decode("ascii"),
    }


def test_gemini_uses_default_model(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

    use_transport(monkeypatch, handler)
    assert op.GEMINI_MODEL == "gemini-2.0-flash"
    assert op.transcribe_online("gemini", b"x", mime="audio/mpeg", creds=CREDS["gemini"]) == "ok"
    assert seen["path"].endswith("models/gemini-2.0-flash:generateContent")


def test_elevenlabs_posts_multipart_and_parses_text(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["content_type"] = request.headers["content-type"]
        seen["key"] = request.headers["xi-api-key"]
        seen["body"] = request.content
        return httpx.Response(200, json={"text": "转写完成", "language_code": "zh"})

    use_transport(monkeypatch, handler)
    text = op.transcribe_online("elevenlabs", b"ID3eleven", mime="audio/mpeg", creds=CREDS["elevenlabs"])

    assert text == "转写完成"
    assert seen["key"] == "key-1"
    assert seen["content_type"].startswith("multipart/form-data; boundary=")
    assert b'name="model_id"' in seen["body"]
    assert b"scribe_v1" in seen["body"]
    assert b"ID3eleven" in seen["body"]


def test_tencent_signs_and_parses_result(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["host"] = request.url.host
        seen["headers"] = request.headers
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"Response": {"Result": "腾讯转写结果", "RequestId": "req-1"}})

    use_transport(monkeypatch, handler)
    text = op.transcribe_online("tencent", b"ID3tencent", mime="audio/mpeg", creds=CREDS["tencent"])

    assert text == "腾讯转写结果"
    assert seen["host"] == "asr.tencentcloudapi.com"
    assert seen["headers"]["x-tc-action"] == "SentenceRecognition"
    assert seen["headers"]["x-tc-version"] == "2019-06-14"
    assert seen["headers"]["x-tc-region"] == "ap-shanghai"
    authorization = seen["headers"]["authorization"]
    assert authorization.startswith("TC3-HMAC-SHA256 Credential=AKIDtest/")
    assert "/asr/tc3_request, SignedHeaders=content-type;host;x-tc-action, Signature=" in authorization
    body = seen["body"]
    assert body["EngSerViceType"] == "16k_zh"
    assert body["SourceType"] == 1
    assert body["VoiceFormat"] == "mp3"
    assert body["DataLen"] == len(b"ID3tencent")
    assert base64.b64decode(body["Data"]) == b"ID3tencent"


def test_tencent_error_payload_raises(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        payload = {
            "Response": {
                "Error": {"Code": "FailedOperation.ErrorRecognize", "Message": "音频解码失败"},
                "RequestId": "req-2",
            }
        }
        return httpx.Response(200, json=payload)

    use_transport(monkeypatch, handler)
    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online("tencent", b"x", mime="audio/mpeg", creds=CREDS["tencent"])
    message = str(excinfo.value)
    assert "FailedOperation.ErrorRecognize" in message
    assert "音频解码失败" in message


def test_tc3_canonical_request_matches_official_example():

    payload = '{"Limit": 1, "Filters": [{"Values": ["\\u672a\\u547d\\u540d"], "Name": "instance-name"}]}'
    canonical = op._tc3_canonical_request("DescribeInstances", payload, host="cvm.tencentcloudapi.com")
    assert "x-tc-action:describeinstances" in canonical
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert digest == "7019a55be8395899b900fb5564e4200d984910f34794a27cb3fb7d10ff6a1e84"


def test_tc3_sign_builds_authorization_header():
    auth = op._tc3_sign("AKIDtest", "secret", "SentenceRecognition", "{}", timestamp=1551113065)
    assert auth.startswith("TC3-HMAC-SHA256 Credential=AKIDtest/2019-02-25/asr/tc3_request")
    assert "SignedHeaders=content-type;host;x-tc-action" in auth
    signature = auth.rsplit("Signature=", 1)[1]
    assert len(signature) == 64
    assert set(signature) <= set("0123456789abcdef")

    assert op._tc3_sign("AKIDtest", "secret", "SentenceRecognition", "{}", timestamp=1551113065) == auth
    changed = op._tc3_sign("AKIDtest", "secret", "SentenceRecognition", '{"a":1}', timestamp=1551113065)
    assert changed != auth


def test_soniox_uploads_polls_and_joins_tokens(monkeypatch):
    calls = []
    polls = {"n": 0}
    sleeps = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append((request.method, path))
        if path == "/v1/files":
            assert request.headers["authorization"] == "Bearer key-1"
            assert b'name="file"' in request.content
            return httpx.Response(200, json={"id": "file-1"})
        if path == "/v1/transcriptions" and request.method == "POST":
            assert json.loads(request.content) == {"file_id": "file-1", "model": "stt-rt-v3"}
            return httpx.Response(200, json={"id": "tr-1", "status": "queued"})
        if path == "/v1/transcriptions/tr-1":
            polls["n"] += 1
            status = "processing" if polls["n"] == 1 else "completed"
            return httpx.Response(200, json={"id": "tr-1", "status": status})
        if path == "/v1/transcriptions/tr-1/transcript":
            tokens = [{"text": "你好"}, {"text": "，"}, {"text": "世界"}]
            return httpx.Response(200, json={"tokens": tokens})
        raise AssertionError(f"unexpected request {request.method} {path}")

    use_transport(monkeypatch, handler)
    monkeypatch.setattr(op, "_pause", sleeps.append)

    text = op.transcribe_online("soniox", b"audio-bytes", mime="audio/mpeg", creds=CREDS["soniox"], timeout=30)

    assert text == "你好，世界"
    assert polls["n"] == 2
    assert sleeps and sleeps[0] <= op.SONIOX_POLL_INTERVAL
    assert [method for method, _ in calls] == ["POST", "POST", "GET", "GET", "GET"]


def test_soniox_failed_status_raises(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/files":
            return httpx.Response(200, json={"id": "file-1"})
        if path == "/v1/transcriptions" and request.method == "POST":
            return httpx.Response(200, json={"id": "tr-1", "status": "queued"})
        payload = {"id": "tr-1", "status": "failed", "error_message": "unsupported audio"}
        return httpx.Response(200, json=payload)

    use_transport(monkeypatch, handler)
    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online("soniox", b"x", mime="audio/mpeg", creds=CREDS["soniox"], timeout=30)
    assert "unsupported audio" in str(excinfo.value)


def test_soniox_poll_timeout_raises_clear_error(monkeypatch):
    clock = {"now": 100.0}

    def fake_now() -> float:
        return clock["now"]

    def fake_pause(seconds: float) -> None:
        clock["now"] += max(seconds, 0.1)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/files":
            return httpx.Response(200, json={"id": "file-1"})
        if path == "/v1/transcriptions" and request.method == "POST":
            return httpx.Response(200, json={"id": "tr-1", "status": "queued"})
        return httpx.Response(200, json={"id": "tr-1", "status": "processing"})

    use_transport(monkeypatch, handler)
    monkeypatch.setattr(op, "_now", fake_now)
    monkeypatch.setattr(op, "_pause", fake_pause)

    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online("soniox", b"x", mime="audio/mpeg", creds=CREDS["soniox"], timeout=5)
    message = str(excinfo.value)
    assert "轮询超时" in message
    assert "tr-1" in message


def test_unknown_engine_raises():
    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online("baidu", b"x", mime="audio/mpeg")
    assert str(excinfo.value) == "baidu: 未知的在线引擎"


def test_empty_audio_raises():
    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online("gemini", b"", mime="audio/mpeg", creds=CREDS["gemini"])
    assert "音频为空" in str(excinfo.value)


@pytest.mark.parametrize(
    ("engine", "creds", "fragment"),
    [
        ("volc", {}, "appId"),
        ("volc", {"appId": "app-1"}, "token"),
        ("gemini", {}, "apiKey"),
        ("elevenlabs", {}, "apiKey"),
        ("tencent", {}, "secretId"),
        ("tencent", {"secretId": "AKIDtest"}, "secretKey"),
        ("soniox", {}, "apiKey"),
    ],
)
def test_missing_credentials_raise(engine, creds, fragment):
    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online(engine, b"x", mime="audio/mpeg", creds=creds)
    assert f"{engine}: 缺少 {fragment}" in str(excinfo.value)


@pytest.mark.parametrize("engine", ENGINES)
def test_network_error_becomes_provider_error(monkeypatch, engine):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("connect timeout", request=request)

    use_transport(monkeypatch, handler)
    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online(engine, b"x", mime="audio/mpeg", creds=CREDS[engine])
    message = str(excinfo.value)
    assert message.startswith(f"{engine}: 网络不可达：")
    assert "connect timeout" in message


def test_http_error_body_is_reported(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream boom")

    use_transport(monkeypatch, handler)
    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online("gemini", b"x", mime="audio/mpeg", creds=CREDS["gemini"])
    message = str(excinfo.value)
    assert "HTTP 500" in message
    assert "upstream boom" in message


def test_non_json_response_is_reported(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>blocked</html>")

    use_transport(monkeypatch, handler)
    with pytest.raises(op.AsrProviderError) as excinfo:
        op.transcribe_online("elevenlabs", b"x", mime="audio/mpeg", creds=CREDS["elevenlabs"])
    assert "不是 JSON" in str(excinfo.value)
