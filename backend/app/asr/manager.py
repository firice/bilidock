from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path
from typing import Any

from .. import media_rules, runtime_settings
from ..bili import video as video_service
from ..bili.client import BiliClient
from ..config import Settings
from ..jobs import JobContext, JobManager, error_summary
from ..media_token import ALLOWED_MEDIA_HOSTS, BILIBILI_AUDIO_HOSTS, is_allowed
from ..store import Store
from . import engine as asr_engine
from . import formats as asr_formats
from . import llm as asr_llm


class AsrManager:
    def __init__(self, settings: Settings, client: BiliClient, store: Store, jobs: JobManager):
        self.settings = settings
        self.client = client
        self.store = store
        self.jobs = jobs
        Path(settings.subtitle_dir).mkdir(parents=True, exist_ok=True)

    def start(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.jobs.submit("asr", payload, self._run)

    def effective_settings(self) -> Settings:

        return runtime_settings.resolve(self.settings, self.store)

    async def _fetch_cid(self, bvid: str, page: int) -> int:
        from ..bili.session import bili_session

        async with bili_session(self.settings, self.store) as client:
            pages = await video_service.get_pages(client, bvid)
        if not pages:
            return 0
        chosen = next((p for p in pages if int(p.get("page") or 0) == int(page)), pages[0])
        return int(chosen.get("cid") or 0)

    async def _fetch_playurl(self, bvid: str, cid: int, payload: dict[str, Any]) -> dict[str, Any]:
        from ..bili.session import bili_session

        async with bili_session(self.settings, self.store) as client:
            return await video_service.get_playurl(
                client,
                self.settings,
                bvid,
                cid,
                qn=int(payload.get("qn") or self.settings.default_quality),
                bangumi=bool(payload.get("bangumi")),
            )

    async def _fetch_sponsor(self, bvid: str) -> list[dict[str, Any]]:
        from ..bili import video as video_service
        from ..bili.session import bili_session

        prefs = self.store.get("prefs") or {}
        async with bili_session(self.settings, self.store) as client:
            return await video_service.get_sponsor_segments(
                client,
                bvid,
                servers=prefs.get("sponsorServers"),
                categories=prefs.get("sponsorCategories"),
            )

    def _audio_input(
        self, ctx: JobContext, payload: dict[str, Any]
    ) -> tuple[list[str], dict[str, str] | None, Path | None]:
        source = payload.get("source") or "bilibili"
        if source == "upload":
            path = Path(payload.get("audioPath") or "")
            if not path.exists():
                raise RuntimeError("上传的音频文件不存在")
            return [str(path)], None, path
        if source == "url":
            url = payload.get("url") or ""
            if not url or not is_allowed(url):
                raise RuntimeError("不支持的音频地址")
            return [url], {"Referer": "https://www.bilibili.com/", "User-Agent": self.settings.user_agent}, None
        bvid = payload.get("bvid") or ""
        cid = int(payload.get("cid") or 0)
        if bvid and not cid:
            cid = asyncio.run(self._fetch_cid(bvid, int(payload.get("page") or 1)))
        if not bvid or not cid:
            raise RuntimeError("缺少视频参数（bvid/cid）")
        ctx.update(stage="获取音频流", progress=0.04)
        play = asyncio.run(self._fetch_playurl(bvid, cid, payload))
        if play.get("dash"):
            audios = play.get("audios") or []
            usable_audios = [
                audio for audio in audios if isinstance(audio, dict) and str(audio.get("rawUrl") or "").strip()
            ]
            if not usable_audios:
                raise RuntimeError("该视频没有独立音频流")
            best = max(usable_audios, key=lambda a: int(a.get("bandwidth") or 0))
            url = best.get("rawUrl")
            candidates = [str(url)]
            candidates.extend(str(item) for item in (best.get("rawBackupUrls") or []) if str(item or "").strip())
            label = best.get("label")
            ctx.update(message=f"音轨：{label}")
            return candidates, {"Referer": "https://www.bilibili.com/", "User-Agent": self.settings.user_agent}, None
        durl = (play.get("durl") or [{}])[0]
        if not durl.get("rawUrl"):
            raise RuntimeError("没有可用的音频流")
        candidates = [durl["rawUrl"]]
        candidates.extend(str(item) for item in (durl.get("rawBackupUrls") or []) if str(item or "").strip())
        return candidates, {"Referer": "https://www.bilibili.com/", "User-Agent": self.settings.user_agent}, None

    def _write_subtitles(self, job_id: str, segments: list[Any]) -> dict[str, str]:
        base = Path(self.settings.subtitle_dir)
        paths = {
            "srt": base / f"{job_id}.srt",
            "vtt": base / f"{job_id}.vtt",
            "ass": base / f"{job_id}.ass",
            "txt": base / f"{job_id}.txt",
            "json": base / f"{job_id}.json",
        }
        paths["srt"].write_text(asr_formats.to_srt(segments), encoding="utf-8")
        paths["vtt"].write_text(asr_formats.to_vtt(segments), encoding="utf-8")
        paths["ass"].write_text(asr_formats.to_ass(segments), encoding="utf-8")
        paths["txt"].write_text(asr_formats.to_txt(segments), encoding="utf-8")
        paths["json"].write_text(
            asr_formats.to_json(
                segments,
                {
                    "jobId": job_id,
                    "generatedAt": int(time.time()),
                    "engine": "BiliDock ASR",
                },
            ),
            encoding="utf-8",
        )
        return {k: str(v) for k, v in paths.items()}

    def _run(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:

        settings = self.effective_settings()
        language = payload.get("language") or settings.asr_language or "auto"
        model = payload.get("model") or settings.asr_model
        translate_to = payload.get("translateTo") or ""
        translate_model = payload.get("translateModel") or ""
        want_summary = bool(payload.get("summary"))
        title = payload.get("title") or payload.get("bvid") or "音频转写"

        ctx.update(stage="检查转写引擎", progress=0.02)
        transcriber = asr_engine.create_transcriber(settings)
        available, reason = transcriber.is_available()
        if not available:
            raise RuntimeError(reason)

        ctx.update(stage="准备音频", progress=0.03)
        sources, headers, uploaded = self._audio_input(ctx, payload)
        source = payload.get("source") or "bilibili"
        allowed_audio_hosts = BILIBILI_AUDIO_HOSTS if source == "bilibili" else ALLOWED_MEDIA_HOSTS
        ctx.check()
        audio_path = Path(settings.tmp_dir) / f"asr-{ctx.job_id}.mp3"
        try:
            ctx.update(stage="提取音频", progress=0.05, message="正在解码为 16kHz 单声道")
            last_error: Exception | None = None
            for source_url in sources:
                try:
                    audio_path = asr_engine.extract_audio(
                        source_url,
                        audio_path,
                        ffmpeg_bin=settings.ffmpeg_bin,
                        headers=headers,
                        allowed_hosts=allowed_audio_hosts,
                        allow_unlisted_https_redirects=source == "url",
                        require_audio_stream=True,
                        ffprobe_bin=settings.ffprobe_bin,
                    )
                    break
                except asr_engine.AudioExtractionError as exc:
                    last_error = exc
                    audio_path.unlink(missing_ok=True)
            else:
                if last_error is not None:
                    raise last_error
                raise RuntimeError("没有可用的音频流")
            if not audio_path.exists() or audio_path.stat().st_size < 1024:
                raise RuntimeError("音频提取失败：输出文件为空")
            duration = asr_engine.probe_duration(audio_path, settings.ffprobe_bin) or float(
                payload.get("duration") or 0
            )
            ctx.check()

            skip_sponsor = bool(payload.get("skipSponsor"))
            skip_silence = bool(payload.get("skipSilence"))
            removed: list[tuple[float, float]] = []
            sponsor_count = 0
            silence_ranges: list[tuple[float, float]] = []
            keep: list[tuple[float, float]] = []
            if skip_sponsor and payload.get("bvid"):
                ctx.update(stage="获取标记片段", progress=0.08)
                try:
                    sponsor = asyncio.run(self._fetch_sponsor(payload.get("bvid") or ""))
                except Exception:
                    sponsor = []
                sponsor_count = len(sponsor)
                removed += [(float(item["start"]), float(item["end"])) for item in sponsor]
            if skip_silence:
                ctx.update(stage="检测无声片段", progress=0.09)
                silence_ranges = media_rules.detect_silences(
                    audio_path,
                    settings.ffmpeg_bin,
                    noise_db=float(payload.get("silenceDb") or -32.0),
                    min_seconds=float(payload.get("silenceMin") or 0.8),
                )
                removed += silence_ranges
            if removed and duration > 0:
                keep = media_rules.keep_ranges(duration, removed)
                if keep and (len(keep) > 1 or keep[0][0] > 0.05):
                    ctx.update(
                        stage="剪掉规则片段",
                        progress=0.10,
                        message=media_rules.rule_summary(sponsor_count, silence_ranges),
                    )
                    cut_path = media_rules.cut_audio(
                        audio_path,
                        media_rules.temp_output(Path(settings.tmp_dir), f"asr-cut-{ctx.job_id}", ".m4a"),
                        keep,
                        settings.ffmpeg_bin,
                    )
                    audio_path.unlink(missing_ok=True)
                    audio_path = cut_path
            ctx.check()

            def progress(frac: float, stage_text: str) -> None:
                ctx.update(progress=0.12 + 0.76 * max(0.0, min(1.0, frac)), stage=stage_text)
                ctx.check()

            options = asr_engine.TranscribeOptions(
                language=None if language in ("", "auto", "detect") else language,
                model=model,
                beam_size=settings.asr_beam_size,
                vad=settings.asr_vad,
                prompt=(payload.get("prompt") or "")[:500],
            )
            ctx.update(stage="语音识别中", progress=0.12, message=f"模型：{transcriber.model_name}")
            transcript = transcriber.transcribe(audio_path, options, progress)
            segments = [asr_formats.Segment(start=s.start, end=s.end, text=s.text) for s in transcript.segments]
            if keep:
                media_rules.remap_segments(segments, keep)
            if not segments:
                raise RuntimeError("没有识别到任何语音内容")
            segments = asr_formats.merge_short(segments)
            ctx.check()

            files = self._write_subtitles(ctx.job_id, segments)
            result: dict[str, Any] = {
                "jobId": ctx.job_id,
                "title": title,
                "bvid": payload.get("bvid") or "",
                "cid": payload.get("cid") or 0,
                "page": payload.get("page") or 1,
                "language": transcript.language or language,
                "languageProbability": round(float(transcript.language_probability or 0), 4),
                "duration": round(float(transcript.duration or duration or 0), 2),
                "provider": transcript.provider or transcriber.name,
                "model": transcript.model or transcriber.model_name,
                "skippedSponsor": sponsor_count,
                "skippedSilence": len(silence_ranges),
                "skippedRanges": len(removed) if keep else 0,
                "segmentCount": len(segments),
                "segments": [{"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text} for s in segments],
                "translatedSegments": None,
                "translationLanguage": "",
                "subtitleUrls": {
                    fmt: f"/api/asr/jobs/{ctx.job_id}/subtitle?format={fmt}"
                    for fmt in ("srt", "vtt", "ass", "txt", "json")
                },
                "files": files,
                "summary": None,
                "source": payload.get("source") or "bilibili",
                "audioUrl": "",
            }
            if settings.asr_keep_audio:
                kept = Path(settings.download_dir) / f"srcaudio-{ctx.job_id}.mp3"
                shutil.copy2(audio_path, kept)
                result["audioUrl"] = f"/api/asr/jobs/{ctx.job_id}/audio"

            if translate_to:
                ctx.update(stage="翻译字幕", progress=0.9, message=f"目标语言：{translate_to}")
                try:
                    used_models: list[str] = []
                    translated = asyncio.run(
                        asr_llm.translate_segments(
                            settings,
                            segments,
                            translate_to,
                            model=translate_model,
                            progress=lambda p, msg: ctx.update(progress=0.90 + 0.05 * p, stage=msg),
                            on_model=used_models.append,
                        )
                    )
                    if used_models or translate_model:
                        result["translationModel"] = used_models[0] if used_models else translate_model
                    tfiles = self._write_subtitles(f"{ctx.job_id}.translated", translated)
                    ctx.store.set(
                        f"asr:{ctx.job_id}:translated",
                        [{"start": s.start, "end": s.end, "text": s.text} for s in translated],
                    )
                    result["translatedSegments"] = [
                        {"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text} for s in translated
                    ]
                    result["translationLanguage"] = translate_to
                    result["translatedSubtitleUrls"] = {
                        fmt: f"/api/asr/jobs/{ctx.job_id}/subtitle?format={fmt}&translated=1"
                        for fmt in ("srt", "vtt", "ass", "txt")
                    }
                    result["translatedFiles"] = tfiles
                except Exception as exc:
                    result["translationError"] = error_summary(str(exc))

            if want_summary:
                ctx.update(stage="生成摘要", progress=0.96)
                summary_models: list[str] = []
                try:
                    summary = asyncio.run(
                        asr_llm.summarize(settings, segments, language="zh", on_model=summary_models.append)
                    )
                    summary_model = summary.pop("model", "")
                    if summary_model or summary_models:
                        result["summaryModel"] = summary_model or summary_models[0]
                    result["summary"] = summary
                except Exception as exc:
                    if summary_models:
                        result["summaryModel"] = summary_models[0]
                    result["summaryError"] = error_summary(str(exc))

            ctx.update(stage="完成", progress=0.99, message=f"共 {len(segments)} 条字幕")
            return result
        finally:
            if not settings.asr_keep_audio:
                audio_path.unlink(missing_ok=True)
            if uploaded and payload.get("deleteUpload", True):
                try:
                    uploaded.unlink(missing_ok=True)
                except OSError:
                    pass
