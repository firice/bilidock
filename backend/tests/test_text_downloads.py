from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.downloads import Downloads


class FakeStore:
    def __init__(self) -> None:
        self.updates: list[dict[str, object]] = []

    def update_job(self, _job_id: str, **fields) -> None:
        self.updates.append(fields)


@pytest.fixture()
def settings(tmp_path: Path):
    return SimpleNamespace(
        download_dir=tmp_path / "downloads",
        subtitle_dir=tmp_path / "subtitles",
        tmp_dir=tmp_path / "tmp",
        ffmpeg_bin="ffmpeg",
        user_agent="UA",
    )


@pytest.fixture()
def downloads(settings):
    for path in (settings.download_dir, settings.subtitle_dir, settings.tmp_dir):
        path.mkdir(parents=True, exist_ok=True)
    return Downloads(settings=settings, client=None, store=FakeStore(), jobs=None)


def make_ctx():
    return SimpleNamespace(
        job_id="job-1",
        store=FakeStore(),
        update=lambda **kwargs: None,
        check=lambda: None,
        cancelled=threading.Event(),
    )


def test_subtitle_download_writes_srt(settings, downloads, monkeypatch):
    from app.bili import video as video_service

    (settings.subtitle_dir / video_service.subtitle_filename("BV1xx411c7mD", "zh-CN")).write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n第一句\n\n2\n00:00:03,500 --> 00:00:05,000\n第二句\n",
        encoding="utf-8",
    )

    async def fake_detail(_bvid):
        return {"aid": 12345}

    async def fake_subs(_bvid, _cid, _aid):
        return [{"lan": "zh-CN", "label": "中文（中国）"}, {"lan": "ai-zh", "label": "AI 中文"}]

    monkeypatch.setattr(downloads, "_fetch_detail", fake_detail)
    monkeypatch.setattr(downloads, "_fetch_subtitles", fake_subs)

    result = downloads._run_text(make_ctx(), {"bvid": "BV1xx411c7mD", "cid": 111, "title": "测试"}, "subtitle")
    assert result["kind"] == "subtitle"
    assert result["format"] == "srt"
    body = Path(result["path"]).read_text(encoding="utf-8")
    assert "第一句" in body and "-->" in body
    assert result["filename"].endswith("-zh-CN.srt")


def test_subtitle_download_converts_to_ass(settings, downloads, monkeypatch):
    from app.bili import video as video_service

    (settings.subtitle_dir / video_service.subtitle_filename("BV1xx411c7mD", "zh-CN")).write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n你好\n", encoding="utf-8"
    )

    async def fake_detail(_bvid):
        return {"aid": 1}

    async def fake_subs(_bvid, _cid, _aid):
        return [{"lan": "zh-CN", "label": "中文"}]

    monkeypatch.setattr(downloads, "_fetch_detail", fake_detail)
    monkeypatch.setattr(downloads, "_fetch_subtitles", fake_subs)
    result = downloads._run_text(
        make_ctx(), {"bvid": "BV1xx411c7mD", "cid": 1, "title": "t", "format": "ass"}, "subtitle"
    )
    assert "[Script Info]" in Path(result["path"]).read_text(encoding="utf-8")


def test_subtitle_download_without_subtitles_suggests_asr(settings, downloads, monkeypatch):
    async def fake_detail(_bvid):
        return {"aid": 1}

    async def fake_subs(_bvid, _cid, _aid):
        return []

    monkeypatch.setattr(downloads, "_fetch_detail", fake_detail)
    monkeypatch.setattr(downloads, "_fetch_subtitles", fake_subs)
    with pytest.raises(RuntimeError, match="AI 转写"):
        downloads._run_text(make_ctx(), {"bvid": "BV1xx411c7mD", "cid": 1}, "subtitle")


def test_danmaku_download_writes_ass(downloads, monkeypatch):
    async def fake_danmaku(_cid):
        return [{"t": 1.5, "text": "第一条"}, {"t": 3.0, "text": "第二条"}]

    monkeypatch.setattr(downloads, "_fetch_danmaku", fake_danmaku)
    result = downloads._run_text(make_ctx(), {"bvid": "BV1xx411c7mD", "cid": 7, "title": "弹幕测试"}, "danmaku")
    assert result["kind"] == "danmaku"
    body = Path(result["path"]).read_text(encoding="utf-8")
    assert "第一条" in body and "第二条" in body
    assert result["filename"].endswith("danmaku.ass")


def test_danmaku_download_without_items(downloads, monkeypatch):
    async def fake_danmaku(_cid):
        return []

    monkeypatch.setattr(downloads, "_fetch_danmaku", fake_danmaku)
    with pytest.raises(RuntimeError, match="没有弹幕"):
        downloads._run_text(make_ctx(), {"bvid": "BV1xx411c7mD", "cid": 7}, "danmaku")
