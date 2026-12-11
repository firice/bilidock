from __future__ import annotations

import base64
import hashlib
import hmac
import json

from app.asr import xfyun


def test_build_auth_url_is_signed():
    date = "Mon, 01 Dec 2026 10:00:00 GMT"
    url = xfyun.build_auth_url("100ime-iat-api.xfyun.cn", "key-1", "secret-1", date=date)
    assert url.startswith("wss://100ime-iat-api.xfyun.cn/v2/iat?authorization=")
    assert "&host=100ime-iat-api.xfyun.cn" in url

    origin = f"host: 100ime-iat-api.xfyun.cn\ndate: {date}\nGET /v2/iat HTTP/1.1"
    signature = base64.b64encode(hmac.new(b"secret-1", origin.encode(), hashlib.sha256).digest()).decode()
    expected = base64.b64encode(
        f'api_key="key-1", algorithm="hmac-sha256", headers="host date request-line", signature="{signature}"'.encode()
    ).decode()
    assert expected.replace("+", "%2B").replace("/", "%2F").replace("=", "%3D") in url


def test_frame_payload_first_and_middle():
    first = json.loads(xfyun.frame_payload(0, b"\x01\x02" * 640, "100IME", "zh_cn", True))
    assert first["common"] == {"app_id": "100IME"}
    assert first["business"]["domain"] == "iat"
    assert first["business"]["dwa"] == "wpgs"
    assert first["data"]["status"] == 0
    assert first["data"]["format"] == "audio/L16;rate=16000"
    assert base64.b64decode(first["data"]["audio"]) == b"\x01\x02" * 640
    middle = json.loads(xfyun.frame_payload(1, b"\x03" * 10, "100IME", "zh_cn", False))
    assert "common" not in middle and "business" not in middle
    last = json.loads(xfyun.frame_payload(2, b"", "100IME", "zh_cn", False))
    assert last["data"]["status"] == 2 and last["data"]["audio"] == ""


def test_merge_result_applies_dynamic_correction():
    state: dict[int, str] = {}
    assert xfyun.merge_result(state, {"sn": 0, "ws": [{"cw": [{"w": "你好"}]}]}) == "你好"
    assert xfyun.merge_result(state, {"sn": 1, "ws": [{"cw": [{"w": "世界"}]}]}) == "你好世界"

    assert xfyun.merge_result(state, {"sn": 0, "pgs": "rpl", "rg": [0, 1], "ws": [{"cw": [{"w": "您好"}]}]}) == "您好"


def test_merge_result_skips_empty_words():
    state: dict[int, str] = {}
    result = {"sn": 3, "ws": [{"cw": [{"w": "甲"}]}, {"cw": []}, {}, {"cw": [{"w": "乙"}]}]}
    assert xfyun.merge_result(state, result) == "甲乙"


def test_split_sentences_spreads_over_window():
    text = "第一句话。第二句话比较长一点点！第三句？"
    segments = xfyun.split_sentences(text, 10.0, 40.0)
    assert [s.text for s in segments] == ["第一句话。", "第二句话比较长一点点！", "第三句？"]
    assert segments[0].start == 10.0
    assert abs(segments[-1].end - 40.0) < 0.05

    assert (segments[1].end - segments[1].start) > (segments[0].end - segments[0].start)


def test_split_sentences_empty():
    assert xfyun.split_sentences("", 0, 10) == []
    assert xfyun.split_sentences("   ", 0, 10) == []


def test_language_code_mapping():
    assert xfyun._language_code("en") == "en_us"
    assert xfyun._language_code("") == "zh_cn"
    assert xfyun._language_code("auto") == "zh_cn"


def test_to_pcm_reports_missing_ffmpeg(tmp_path):
    import pytest

    from app.asr.engine import TranscribeError

    with pytest.raises(TranscribeError):
        xfyun.to_pcm(tmp_path / "a.m4a", tmp_path / "a.pcm", "/nonexistent/ffmpeg-binary")


def test_transcriber_requires_ffmpeg_and_key(tmp_path):
    class FakeSettings:
        ffmpeg_bin = "/nonexistent/ffmpeg"
        xfyun_api_key = "k"
        xfyun_api_secret = "s"

    available, reason = xfyun.XfyunTranscriber(FakeSettings()).is_available()
    assert available is False
    assert "ffmpeg" in reason


def test_transcriber_skips_empty_chunks_before_speech(monkeypatch, tmp_path):
    class FakeSettings:
        ffmpeg_bin = "ffmpeg"
        xfyun_api_key = "k"
        xfyun_api_secret = "s"
        xfyun_chunk_seconds = 10
        xfyun_push_delay = 0

    pcm_path = tmp_path / "audio.pcm"

    def fake_to_pcm(_src, out, _ffmpeg):
        out.write_bytes(b"\x00" * (xfyun.SAMPLE_RATE * 2 * 20))
        return out

    monkeypatch.setattr(xfyun, "to_pcm", fake_to_pcm)
    transcriber = xfyun.XfyunTranscriber(FakeSettings())
    responses = iter(("", "后面有人说话。"))
    monkeypatch.setattr(transcriber, "_recognise", lambda _piece, _language: next(responses))

    transcript = transcriber.transcribe(tmp_path / "source.m4a", xfyun.TranscribeOptions())

    assert [segment.text for segment in transcript.segments] == ["后面有人说话。"]
    assert transcript.segments[0].start >= 10


def test_transcriber_rejects_audio_when_all_chunks_are_empty(monkeypatch, tmp_path):
    import pytest

    class FakeSettings:
        ffmpeg_bin = "ffmpeg"
        xfyun_api_key = "k"
        xfyun_api_secret = "s"
        xfyun_chunk_seconds = 10
        xfyun_push_delay = 0

    def fake_to_pcm(_src, out, _ffmpeg):
        out.write_bytes(b"\x00" * (xfyun.SAMPLE_RATE * 2 * 20))
        return out

    monkeypatch.setattr(xfyun, "to_pcm", fake_to_pcm)
    transcriber = xfyun.XfyunTranscriber(FakeSettings())
    monkeypatch.setattr(transcriber, "_recognise", lambda _piece, _language: "")

    with pytest.raises(xfyun.TranscribeError, match="没有返回文字"):
        transcriber.transcribe(tmp_path / "source.m4a", xfyun.TranscribeOptions())
