from __future__ import annotations

from app.asr import formats
from app.asr.formats import Segment


def test_srt_roundtrip():
    segments = [
        Segment(0.0, 1.25, "你好，世界"),
        Segment(2.5, 4.0, "第二句\n换行"),
        Segment(4.0, 4.0, "  "),
    ]
    srt = formats.to_srt(segments)
    assert "00:00:00,000 --> 00:00:01,250" in srt
    assert "00:00:02,500 --> 00:00:04,000" in srt
    parsed = formats.parse_srt(srt)
    assert len(parsed) == 2
    assert parsed[0].start == 0 and parsed[0].end == 1.25
    assert parsed[0].text == "你好，世界"
    assert parsed[1].text == "第二句 换行"


def test_vtt_and_ass():
    segments = [Segment(1.5, 3.25, "带 {花括号} 与\\反斜杠")]
    vtt = formats.to_vtt(segments)
    assert vtt.startswith("WEBVTT")
    assert "00:00:01.500 --> 00:00:03.250" in vtt
    ass = formats.to_ass(segments)
    assert "[V4+ Styles]" in ass
    assert "0:00:01.50,0:00:03.25" in ass
    assert "｛花括号｝" in ass
    assert "\\\\反斜杠" in ass


def test_text_and_json():
    segments = [Segment(0, 1, "第一句。"), Segment(1, 2.4, "第二句。"), Segment(9, 10, "新段落。")]
    text = formats.to_txt(segments)
    assert "第一句。第二句。" in text
    assert "新段落。" in text
    payload = formats.to_json(segments, {"jobId": "abc"})
    assert '"jobId": "abc"' in payload
    assert '"start": 9.0' in payload


def test_merge_short():
    segments = [
        Segment(0, 0.5, "嗯"),
        Segment(0.6, 1.0, "那个"),
        Segment(1.1, 1.6, "我们开始吧"),
        Segment(5, 6, "这是一个足够长的完整句子，不应该被合并。"),
        Segment(6.1, 6.5, "短句"),
    ]
    merged = formats.merge_short(segments)
    assert merged[0].start == 0
    assert "嗯" in merged[0].text and "我们开始吧" in merged[0].text
    assert merged[0].end == 1.6
    assert len(merged) == 3
    assert merged[1].text.startswith("这是一个足够长")


def test_shift_clip():
    segments = [Segment(1, 3, "a"), Segment(5, 7, "b")]
    shifted = formats.shift(segments, 2)
    assert shifted[0].start == 3
    clipped = formats.clip(shifted, 4, 8)
    assert len(clipped) == 2
    assert clipped[0].start == 0 and clipped[0].end == 1
    assert clipped[0].text == "a"
    assert clipped[1].start == 3 and clipped[1].end == 4
    assert clipped[1].text == "b"
