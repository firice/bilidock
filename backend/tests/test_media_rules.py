from __future__ import annotations

import asyncio
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import media_rules
from app.asr import engine as asr_engine
from app.asr import formats as asr_formats
from app.bili import video as video_service


def test_merge_ranges_coalesces_and_sorts():
    merged = media_rules.merge_ranges([(10, 12), (11.5, 15), (3, 4), (30, 31)])
    assert merged == [(3.0, 4.0), (10.0, 15.0), (30.0, 31.0)]


def test_merge_ranges_drops_zero_length():
    assert media_rules.merge_ranges([(5, 5.01), (7, 9)]) == [(7.0, 9.0)]


def test_keep_ranges_is_complement():
    assert media_rules.keep_ranges(100, [(10, 20), (30, 35)]) == [
        (0.0, 10.0),
        (20.0, 30.0),
        (35.0, 100.0),
    ]
    assert media_rules.keep_ranges(10, []) == [(0.0, 10.0)]
    assert media_rules.keep_ranges(10, [(0, 10)]) == []


def test_clamp_ranges_respects_duration():
    assert media_rules.clamp_ranges([(-5, 2), (8, 30)], 10) == [(0.0, 2.0), (8.0, 10.0)]


def test_remap_time_and_segments():
    keep = [(0.0, 10.0), (20.0, 100.0)]
    assert media_rules.remap_time(5, keep) == 5.0
    assert media_rules.remap_time(15, keep) == 25.0
    assert media_rules.remap_time(999, keep) == 100.0
    segments = [
        asr_formats.Segment(start=1.0, end=4.0, text="第一句"),
        asr_formats.Segment(start=12.0, end=14.0, text="第二句"),
    ]
    media_rules.remap_segments(segments, keep)
    assert (segments[1].start, segments[1].end) == (22.0, 24.0)


def test_detect_silences_parses_ffmpeg_log(monkeypatch, tmp_path):
    log = """
[silencedetect @ 0x1] silence_start: 5.5
[silencedetect @ 0x1] silence_end: 8.2 | silence_duration: 2.7
[silencedetect @ 0x1] silence_start: 30
[silencedetect @ 0x1] silence_end: 33 | silence_duration: 3
"""
    captured: dict[str, list[str]] = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return SimpleNamespace(returncode=0, stdout="", stderr=log)

    monkeypatch.setattr(subprocess, "run", fake_run)
    ranges = media_rules.detect_silences(tmp_path / "a.mp3", "ffmpeg", noise_db=-30, min_seconds=1.5)
    assert ranges == [(5.5, 8.2), (30.0, 33.0)]
    joined = " ".join(captured["cmd"])
    assert "silencedetect=noise=-30dB:d=1.5" in joined
    assert captured["cmd"][captured["cmd"].index("-protocol_whitelist") + 1] == "file,pipe"
    assert captured["cmd"][captured["cmd"].index("-map") + 1] == "0:a:0"


def test_detect_silences_missing_ffmpeg_raises(tmp_path):
    with pytest.raises(media_rules.RuleError):
        media_rules.detect_silences(tmp_path / "a.mp3", "/nonexistent/ffmpeg")


def test_detect_silences_reports_ffmpeg_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr="decoder failed"),
    )
    with pytest.raises(media_rules.RuleError, match="检测静音失败"):
        media_rules.detect_silences(tmp_path / "a.mp3", "ffmpeg")


def test_cut_audio_copy_path_when_nothing_cut(monkeypatch, tmp_path):
    out = tmp_path / "out.m4a"
    captured: dict[str, list[str]] = {}

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"x" * 2048)
        captured["cmd"] = cmd
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    media_rules.cut_audio(tmp_path / "in.m4a", out, [(0.0, 60.0)], "ffmpeg")
    assert "-c" in captured["cmd"] and "copy" in captured["cmd"]
    assert "-filter_complex" not in captured["cmd"]
    assert captured["cmd"].count("-map") == 1
    assert captured["cmd"][captured["cmd"].index("-map") + 1] == "0:a:0"


def test_cut_audio_uses_concat_filter(monkeypatch, tmp_path):
    out = tmp_path / "out.m4a"
    captured: dict[str, list[str]] = {}

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"y" * 2048)
        captured["cmd"] = cmd
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    media_rules.cut_audio(tmp_path / "in.m4a", out, [(0.0, 10.0), (20.0, 30.0)], "ffmpeg")
    assert "-filter_complex" in captured["cmd"]
    graph = captured["cmd"][captured["cmd"].index("-filter_complex") + 1]
    assert "atrim=start=0.000:end=10.000" in graph
    assert "concat=n=2:v=0:a=1" in graph
    assert captured["cmd"].count("-map") == 1
    assert captured["cmd"][captured["cmd"].index("-map") + 1] == "[out]"


def test_cut_audio_reports_failure(monkeypatch, tmp_path):
    def fake_run(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stderr="boom", stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(media_rules.RuleError, match="剪裁音频失败"):
        media_rules.cut_audio(tmp_path / "in.m4a", tmp_path / "o.m4a", [(0.0, 5.0)], "ffmpeg")


def test_silence_payload_shape():
    payload = media_rules.silence_payload([(1.0, 2.5), (5.0, 6.0)], 10.0)
    assert payload["count"] == 2
    assert payload["removed"] == 2.5
    assert payload["duration"] == 10.0
    assert payload["segments"][0] == {"start": 1.0, "end": 2.5}


def test_rule_summary_text():
    assert media_rules.rule_summary(0, []) == ""
    text = media_rules.rule_summary(2, [(0, 3), (10, 12)])
    assert "跳过标记片段 2 段" in text and "跳过无声 2 段" in text


async def test_analyse_silence_keeps_event_loop_responsive(monkeypatch, tmp_path):

    settings = SimpleNamespace(
        tmp_dir=str(tmp_path),
        ffmpeg_bin="ffmpeg",
        ffprobe_bin="ffprobe",
        user_agent="UA",
    )

    async def fake_playurl(client, settings, bvid, cid, qn=32):
        return {"audios": [{"bandwidth": 128000, "rawUrl": "https://x/a.m4a"}], "duration": 10}

    extract_kwargs = {}

    def slow_extract(*args, **kwargs):
        extract_kwargs.update(kwargs)
        time.sleep(0.3)

    monkeypatch.setattr(video_service, "get_playurl", fake_playurl)
    monkeypatch.setattr(asr_engine, "extract_audio", slow_extract)
    monkeypatch.setattr(asr_engine, "probe_duration", lambda *a, **k: 10.0)
    monkeypatch.setattr(media_rules, "detect_silences", lambda *a, **k: [(2.0, 3.0)])

    stop = [False]
    ticks = [0]

    async def ticker():
        while not stop[0]:
            ticks[0] += 1
            await asyncio.sleep(0.01)

    task = asyncio.create_task(ticker())
    try:
        payload = await media_rules.analyse_silence(None, settings, "BV1", 123)
    finally:
        stop[0] = True
        await task

    assert payload["duration"] == 10.0
    assert payload["count"] == 1
    assert extract_kwargs["allowed_hosts"] is None
    assert extract_kwargs["allow_unlisted_https_redirects"] is True
    assert extract_kwargs["require_audio_stream"] is True
    assert extract_kwargs["ffprobe_bin"] == settings.ffprobe_bin

    assert ticks[0] >= 5, f"事件循环被阻塞了，心跳只跑了 {ticks[0]} 次"
