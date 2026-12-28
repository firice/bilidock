from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from .bili import sizes as size_probe
from .media_token import bilibili_media_proxied, sign

PLAYURL_URL = "https://api.bilibili.com/x/player/playurl"
PGC_PLAYURL_URL = "https://api.bilibili.com/pgc/player/web/v2/playurl"

QUALITY_LABELS = {
    127: "8K 超高清",
    126: "杜比视界",
    125: "HDR 真彩",
    120: "4K 超清",
    116: "1080P60",
    112: "1080P+",
    80: "1080P 高清",
    74: "720P60",
    64: "720P 高清",
    32: "480P 清晰",
    16: "360P 流畅",
}


TRY_LOOK_PARAMS = {"fnval": 16, "fourk": 1, "qn": 127, "try_look": 1, "mobi_app": "android", "platform": "android"}

SESSION_TTL = 45 * 60
MAX_SESSIONS = 2
STDERR_TAIL_BYTES = 16 * 1024
STDERR_READ_BYTES = 4096
STDERR_ERROR_CHARS = 2000
SEGMENT_WAIT_TIMEOUT = 3.0
SEGMENT_POLL_INTERVAL = 0.1
SEGMENT_STABLE_POLLS = 1
MAX_SEGMENT_RECOVERIES = 1


class CastError(RuntimeError):
    pass


class CastSegmentError(CastError):
    """A segment is not currently servable, but the client may retry."""

    def __init__(self, message: str, *, status_code: int, code: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def _direct_urls(item: dict[str, Any]) -> list[str]:
    primary = item.get("rawUrl") or item.get("url") or ""
    backups = item.get("rawBackupUrls") or item.get("backupUrls") or item.get("backups") or item.get("backup_url") or []
    return list(dict.fromkeys(str(url).strip() for url in [primary, *backups] if str(url or "").strip()))


def _drain_stderr(stream: Any, tail: bytearray, lock: Any) -> None:
    """Drain a child stderr pipe while retaining only its latest bytes."""
    try:
        while True:
            try:
                chunk = stream.read(STDERR_READ_BYTES)
            except TypeError:
                chunk = stream.read()
            if not chunk:
                return
            chunk = chunk.encode("utf-8", "replace") if isinstance(chunk, str) else bytes(chunk)
            with lock:
                tail.extend(chunk)
                if len(tail) > STDERR_TAIL_BYTES:
                    del tail[:-STDERR_TAIL_BYTES]
    except Exception:
        return


def session_key(bvid: str, cid: int, qn: int) -> str:
    return f"{bvid}.{cid}.{qn}"


def parse_key(key: str) -> tuple[str, int, int]:
    parts = key.split(".")
    if len(parts) != 3:
        raise CastError("投屏地址无效")
    bvid, cid, qn = parts
    try:
        return bvid, int(cid), int(qn)
    except ValueError as exc:
        raise CastError("投屏地址无效") from exc


def signed_key(secret: str, bvid: str, cid: int, qn: int) -> str:
    return sign(secret, session_key(bvid, cid, qn))


def _pick_codec(tracks: list[dict[str, Any]]) -> dict[str, Any]:

    avc = next((t for t in tracks if str(t.get("codecs", "")).startswith("avc1")), None)
    return avc or tracks[0]


def build_qualities(dash: dict[str, Any], support_formats: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:

    labels: dict[int, str] = {}
    for item in support_formats or []:
        try:
            qn = int(item.get("quality") or 0)
        except TypeError, ValueError:
            continue
        label = str(item.get("new_description") or item.get("display_desc") or "").strip()
        if qn and label:
            labels[qn] = label
    grouped: dict[int, list[dict[str, Any]]] = {}
    for track in (dash or {}).get("video") or []:
        try:
            qn = int(track.get("id") or 0)
        except TypeError, ValueError:
            continue
        if qn <= 0:
            continue
        grouped.setdefault(qn, []).append(track)
    qualities = []
    for qn in sorted(grouped, reverse=True):
        tracks = grouped[qn]
        chosen = _pick_codec(tracks)
        height = int(chosen.get("height") or 0)
        qualities.append(
            {
                "qn": qn,
                "label": labels.get(qn) or QUALITY_LABELS.get(qn) or (f"{height}P" if height else f"qn{qn}"),
                "height": height,
                "width": int(chosen.get("width") or 0),
                "codec": str(chosen.get("codecs") or ""),
                "bandwidth": int(chosen.get("bandwidth") or 0),
                "url": str(chosen.get("baseUrl") or chosen.get("base_url") or ""),
                "backups": list(chosen.get("backupUrl") or chosen.get("backup_url") or []),
                "hevOnly": not str(chosen.get("codecs", "")).startswith("avc1"),
            }
        )
    return qualities


def choose_quality(qualities: list[dict[str, Any]], qn: int) -> dict[str, Any]:
    if not qualities:
        raise CastError("没有可用的视频流")
    chosen = next((q for q in qualities if q["qn"] == qn), None)
    return chosen or next((q for q in qualities if q["qn"] <= qn), qualities[-1])


def rewrite_playlist(text: str, sig: str) -> str:

    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            lines.append(line)
            continue
        joiner = "&" if "?" in stripped else "?"
        lines.append(f"{stripped}{joiner}sig={sig}")
    return chr(10).join(lines) + chr(10)


class CastService:
    def __init__(self, settings, client, root: Path | None = None):
        self.settings = settings
        self.client = client
        self._sessions: dict[str, dict[str, Any]] = {}
        self._route_context: dict[tuple[str, int, int], tuple[int, bool, str]] = {}
        self._lock = asyncio.Lock()
        self._root_dir = Path(root) if root else Path(settings.cache_dir) / "cast"

    @property
    def _root(self) -> Path:
        root = self._root_dir
        root.mkdir(parents=True, exist_ok=True)
        return root

    def isolated(self, client=None, tag: str = "") -> CastService:
        root = Path(self.settings.cache_dir) / "cast-dl"
        if tag:
            root = root / tag
        return CastService(self.settings, client or self.client, root=root)

    async def _playurl(self, bvid: str, cid: int, ep_id: int = 0, bangumi: bool = False) -> dict[str, Any]:
        pgc = None
        if bangumi and ep_id:
            from .bili import video as video_service

            try:
                pgc = await video_service.get_playurl(
                    self.client, self.settings, bvid, cid, qn=self.settings.default_quality, bangumi=True, ep_id=ep_id
                )
            except Exception:
                pgc = None
        try:
            payload = await self.client.get_json(
                PLAYURL_URL,
                params={"bvid": bvid, "cid": cid, "otype": "json", **TRY_LOOK_PARAMS},
                wbi=False,
                referer="https://www.bilibili.com/",
                extra_headers={"User-Agent": self.settings.user_agent},
                what="获取投屏地址",
            )
            data = payload.get("data") or {}
        except Exception:
            data = {}
        ugc_video = (data.get("dash") or {}).get("video") or []
        if pgc and pgc.get("qualities") and ugc_video:
            pgc_height = max(int(x.get("height") or 0) for x in pgc["qualities"])
            ugc_height = max(int(x.get("height") or 0) for x in ugc_video)
            if not pgc.get("isPreview") and pgc_height >= ugc_height:
                return pgc
            if ugc_height > pgc_height or pgc.get("isPreview"):
                return data
        if pgc and (pgc.get("qualities") or pgc.get("durl")):
            return pgc
        if not ugc_video:
            durl = data.get("durl") or []
            if any(_direct_urls(item) for item in durl if isinstance(item, dict)):
                return {"durl": durl, "isPreview": bool(data.get("isPreview")), "preview": True}
            raise CastError("这个视频没有可投屏的音视频流")
        return data

    async def options(self, bvid: str, cid: int, ep_id: int = 0, bangumi: bool = False) -> dict[str, Any]:
        data = await self._playurl(bvid, cid, ep_id=ep_id, bangumi=bangumi)
        if data.get("durl"):
            item = next((item for item in data["durl"] if isinstance(item, dict) and _direct_urls(item)), {})
            urls = _direct_urls(item)
            raw = urls[0] if urls else ""
            quality = int(item.get("quality") or 0)
            return {
                "qualities": [
                    {
                        "qn": quality,
                        "label": (QUALITY_LABELS.get(quality) or f"{quality}P") + " 会员预览",
                        "height": quality,
                        "width": 0,
                        "codec": "",
                        "bandwidth": int(item.get("size") or 0),
                        "size": int(item.get("size") or 0),
                        "sizeExact": bool(item.get("size")),
                        "url": bilibili_media_proxied(raw, self.settings.secret_key),
                        "mode": "direct",
                        "preview": True,
                    }
                ],
                "loggedIn": bool(getattr(self.client, "logged_in", False)),
                "audioId": 0,
                "preview": True,
                "note": "当前账号只能获取会员预览片段；登录有权限的账号后可获得完整集。",
            }
        if data.get("qualities"):
            qualities = [dict(item) for item in data["qualities"]]
            audios = [dict(item) for item in data.get("audios") or []]
            for item in qualities:
                item["qn"] = int(item.get("qn") or item.get("id") or 0)
                item.setdefault("mode", "direct" if data.get("isPreview") else "remux")
                item.setdefault("preview", bool(data.get("isPreview")))
            for item in audios:
                item["baseUrl"] = item.get("baseUrl") or item.get("rawUrl") or item.get("url") or ""
            return {
                "qualities": qualities,
                "audios": audios,
                "loggedIn": bool(data.get("isLogin", getattr(self.client, "logged_in", False))),
                "audioId": int((audios[0] if audios else {}).get("id") or 0),
                "preview": bool(data.get("isPreview")),
                "note": "当前账号只能获取会员预览片段；登录有权限的账号后可获得完整集。"
                if data.get("isPreview")
                else "来自当前账号权限的番剧完整播放流。",
            }
        qualities = build_qualities(data.get("dash") or {}, data.get("support_formats") or [])
        if not qualities:
            raise CastError("没有可用的清晰度")
        audios = (data.get("dash") or {}).get("audio") or []
        best_audio = max(audios, key=lambda a: int(a.get("id") or 0)) if audios else None

        await size_probe.probe([q["url"] for q in qualities if q.get("url")])
        audio_url = str(best_audio.get("baseUrl") or best_audio.get("base_url") or "") if best_audio else ""
        audio_size = 0
        if audio_url:
            await size_probe.probe([audio_url])
            audio_size = size_probe.cached_size(audio_url)
        for item in qualities:
            video_size = size_probe.cached_size(item["url"]) if item.get("url") else 0
            if video_size:
                item["size"] = int(video_size) + int(audio_size)
                item["sizeExact"] = True
            item.pop("url", None)
            item.pop("backups", None)
        return {
            "qualities": qualities,
            "loggedIn": bool(getattr(self.client, "logged_in", False)),
            "audioId": int(best_audio.get("id") or 0) if best_audio else 0,
            "note": "服务端把 DASH 音视频轨直封成 HLS（-c copy，不转码），1080P 对游客同样可用。",
        }

    def playlist_url(self, bvid: str, cid: int, qn: int) -> str:
        key = session_key(bvid, cid, qn)
        sig = signed_key(self.settings.secret_key, bvid, cid, qn)
        return f"/api/cast/{key}/index.m3u8?sig={sig}"

    async def ensure(self, bvid: str, cid: int, qn: int, ep_id: int = 0, bangumi: bool = False) -> dict[str, Any]:
        key = session_key(bvid, cid, qn)
        async with self._lock:
            session = self._sessions.get(key)
            if session and session["proc"].poll() is None:
                session["usedAt"] = time.time()
                return session
            if session:
                self._sessions.pop(key, None)
                self._stop(session)
            self._prune()
            if len(self._sessions) >= MAX_SESSIONS:
                oldest = min(self._sessions, key=lambda k: self._sessions[k]["usedAt"])
                self._stop(self._sessions.pop(oldest))
            session = await self._spawn(bvid, cid, qn, key, ep_id=ep_id, bangumi=bangumi)
            self._sessions[key] = session
            return session

    def get(self, key: str) -> dict[str, Any] | None:
        session = self._sessions.get(key)
        if not session:
            return None
        session["usedAt"] = time.time()
        return session

    def _stderr_text(self, session: dict[str, Any]) -> str:
        thread = session.get("stderrThread")
        if thread and thread is not threading.current_thread():
            try:
                thread.join(timeout=0.25)
            except RuntimeError:
                pass
        tail = session.get("stderrTail")
        if tail is not None:
            lock = session.get("stderrLock")
            try:
                if lock is None:
                    raw = bytes(tail)
                else:
                    with lock:
                        raw = bytes(tail)
            except TypeError, ValueError:
                raw = b""
        else:
            stderr = getattr(session.get("proc"), "stderr", None)
            try:
                raw = stderr.read() if stderr is not None else b""
            except OSError, TypeError, ValueError:
                raw = b""
        text = raw if isinstance(raw, str) else bytes(raw).decode("utf-8", "replace") if raw else ""
        return text.strip()[-STDERR_ERROR_CHARS:]

    def _drop_session(self, key: str, session: dict[str, Any]) -> bool:
        if self._sessions.get(key) is not session:
            return False
        self._sessions.pop(key, None)
        self._stop(session)
        return True

    async def _spawn(
        self,
        bvid: str,
        cid: int,
        qn: int,
        key: str,
        ep_id: int = 0,
        bangumi: bool = False,
        video_candidate_index: int = 0,
        *,
        workdir: Path | None = None,
        preserve_workdir: bool = False,
        start_number: int = 0,
    ) -> dict[str, Any]:
        try:
            data = await self._playurl(bvid, cid, ep_id=ep_id, bangumi=bangumi)
        except TypeError as exc:
            if "unexpected keyword" not in str(exc):
                raise
            data = await self._playurl(bvid, cid)
        if data.get("qualities"):
            qualities = [dict(item) for item in data["qualities"]]
            for item in qualities:
                item["qn"] = int(item.get("qn") or item.get("id") or 0)
            chosen = choose_quality(qualities, qn)
            audios = [dict(item) for item in data.get("audios") or []]
            if not audios:
                raise CastError("没有可用的音轨")
            audio = max(audios, key=lambda a: int(a.get("bandwidth") or a.get("id") or 0))
            video_candidates = _direct_urls(chosen)
            if not video_candidates:
                raise CastError("直链播放地址无效")
            video_url = video_candidates[video_candidate_index % len(video_candidates)]
            audio_url = str(audio.get("rawUrl") or audio.get("baseUrl") or audio.get("url") or "")
            duration = int(data.get("duration") or 0)
            single_input = False
        else:
            durl = [dict(item) for item in data.get("durl") or [] if isinstance(item, dict)]
            if not durl and data.get("dash"):
                qualities = build_qualities(data.get("dash") or {}, data.get("support_formats") or [])
                chosen = choose_quality(qualities, qn)
                audios = (data.get("dash") or {}).get("audio") or []
                if not audios:
                    raise CastError("没有可用的音轨")
                audio = max(audios, key=lambda a: int(a.get("id") or 0))
                dash = data.get("dash") or {}
                duration = int(dash.get("duration") or 0) or int(data.get("timelength") or 0) // 1000
                video_candidates = _direct_urls(chosen) or [str(chosen["url"])]
                video_url = video_candidates[video_candidate_index % len(video_candidates)]
                audio_url = str(audio.get("baseUrl") or audio.get("base_url") or "")
                single_input = False
            else:
                item = next((candidate for candidate in durl if _direct_urls(candidate)), None)
                if item is None:
                    raise CastError("没有可用的直链视频流")
                direct_urls = _direct_urls(item)
                try:
                    direct_qn = int(item.get("quality") or item.get("id") or qn or 0)
                except TypeError, ValueError:
                    direct_qn = qn
                direct_qn = direct_qn or qn
                chosen = {
                    "qn": direct_qn,
                    "label": QUALITY_LABELS.get(direct_qn) or (f"{direct_qn}P" if direct_qn else "直链"),
                    "codec": str(item.get("codecs") or ""),
                    "url": direct_urls[0],
                    "rawUrl": direct_urls[0],
                    "length": int(item.get("length") or 0),
                    "candidates": direct_urls,
                }
                video_candidates = list(chosen.get("candidates") or _direct_urls(chosen))
                if not video_candidates:
                    raise CastError("直链播放地址无效")
                video_url = video_candidates[video_candidate_index % len(video_candidates)]
                audio_url = ""
                try:
                    direct_length = int(chosen.get("length") or 0) // 1000
                except TypeError, ValueError:
                    direct_length = 0
                try:
                    duration = int(data.get("duration") or 0)
                except TypeError, ValueError:
                    duration = 0
                duration = direct_length or duration
                single_input = True
        workdir = workdir or self._root / key
        if workdir.exists() and not preserve_workdir:
            shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(parents=True, exist_ok=True)
        headers = f"Referer: https://www.bilibili.com/\r\nUser-Agent: {self.settings.user_agent}\r\nOrigin: https://www.bilibili.com\r\n"
        out = workdir / "index.m3u8"

        def input_args(url: str) -> list[str]:
            return [
                "-reconnect",
                "1",
                "-reconnect_streamed",
                "1",
                "-reconnect_on_network_error",
                "1",
                "-reconnect_on_http_error",
                "408,429,500,502,503,504",
                "-reconnect_delay_max",
                "5",
                "-rw_timeout",
                "30000000",
                "-seekable",
                "0",
                "-headers",
                headers,
                "-i",
                url,
            ]

        cmd = [self.settings.ffmpeg_bin, "-y", "-loglevel", "error"]
        cmd += input_args(video_url)
        if single_input:
            cmd += ["-map", "0:v:0", "-map", "0:a:0?"]
        else:
            cmd += input_args(audio_url)
            cmd += ["-map", "0:v:0", "-map", "1:a:0"]
        cmd += [
            "-c",
            "copy",
            "-f",
            "hls",
            "-hls_time",
            "4",
            "-hls_list_size",
            "0",
            "-hls_playlist_type",
            "event",
        ]
        if preserve_workdir:
            # Keep completed segments and the event playlist when recovering a
            # capture.  append_list lets ffmpeg continue that playlist instead
            # of truncating it while the replacement process starts.
            cmd += ["-hls_flags", "append_list+temp_file", "-start_number", str(max(0, start_number))]
        else:
            # ffmpeg writes a segment to a temporary name and renames it only
            # after the muxer closes it, so readers never observe a partial TS.
            cmd += ["-hls_flags", "temp_file"]
        cmd += [
            "-hls_segment_filename",
            str(workdir / "seg%05d.ts"),
            str(out),
        ]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except OSError as exc:
            if not preserve_workdir:
                shutil.rmtree(workdir, ignore_errors=True)
            raise CastError(f"无法启动 ffmpeg（{self.settings.ffmpeg_bin}）：{exc}") from exc
        stderr_tail = bytearray()
        stderr_lock = threading.Lock()
        stderr_stream = getattr(proc, "stderr", None)
        stderr_thread = None
        if stderr_stream is not None:
            stderr_thread = threading.Thread(
                target=_drain_stderr,
                args=(stderr_stream, stderr_tail, stderr_lock),
                name=f"cast-stderr-{key}",
                daemon=True,
            )
            stderr_thread.start()
        return {
            "key": key,
            "dir": workdir,
            "proc": proc,
            "qn": chosen["qn"],
            "label": chosen["label"],
            "codec": chosen["codec"],
            "duration": duration,
            "videoCandidates": video_candidates,
            "videoCandidateIndex": video_candidate_index % len(video_candidates),
            "epId": ep_id,
            "bangumi": bangumi,
            "createdAt": time.time(),
            "usedAt": time.time(),
            "stderrTail": stderr_tail,
            "stderrLock": stderr_lock,
            "stderrThread": stderr_thread,
            "segmentRecoveries": 0,
        }

    def _stop(self, session: dict[str, Any], *, remove_workdir: bool = True) -> None:
        proc = session.get("proc")
        running = False
        if proc:
            try:
                running = proc.poll() is None
            except AttributeError, OSError, ValueError:
                running = True
            if running:
                try:
                    proc.kill()
                except AttributeError, OSError, ValueError:
                    pass
            try:
                proc.wait(timeout=5)
            except AttributeError, subprocess.TimeoutExpired, OSError, ValueError:
                pass
        stderr_thread = session.get("stderrThread")
        if stderr_thread and stderr_thread is not threading.current_thread():
            try:
                stderr_thread.join(timeout=0.25)
            except RuntimeError:
                pass
        stderr = getattr(proc, "stderr", None) if proc else None
        if stderr is not None:
            try:
                stderr.close()
            except AttributeError, OSError, ValueError:
                pass
        if stderr_thread and stderr_thread is not threading.current_thread():
            try:
                stderr_thread.join(timeout=0.25)
            except RuntimeError:
                pass
        workdir = session.get("dir")
        if remove_workdir and workdir:
            shutil.rmtree(workdir, ignore_errors=True)

    def _prune(self) -> None:
        now = time.time()
        for key, session in list(self._sessions.items()):
            if now - session["usedAt"] > SESSION_TTL:
                self._stop(self._sessions.pop(key))

    async def wait_playlist(self, key: str, timeout: float = 30.0) -> Path:
        session = self.get(key)
        if not session:
            raise CastError("投屏会话已结束，请重新点击投屏")
        playlist = session["dir"] / "index.m3u8"
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                if playlist.exists() and (session["dir"] / "seg00000.ts").exists():
                    return playlist
                if session["proc"].poll() is not None:
                    stderr = self._stderr_text(session)
                    candidates = session.get("videoCandidates") or []
                    next_index = int(session.get("videoCandidateIndex") or 0) + 1
                    if next_index < len(candidates) and self._sessions.get(key) is session:
                        bvid, cid, qn = parse_key(key)
                        self._drop_session(key, session)
                        try:
                            session = await self._spawn(
                                bvid,
                                cid,
                                qn,
                                key,
                                ep_id=int(session.get("epId") or 0),
                                bangumi=bool(session.get("bangumi")),
                                video_candidate_index=next_index,
                            )
                            self._sessions[key] = session
                            playlist = session["dir"] / "index.m3u8"
                            continue
                        except Exception as exc:
                            self._drop_session(key, session)
                            raise CastError("封装失败：" + (stderr or str(exc) or "备用 CDN 也失败")) from exc
                    if not playlist.exists():
                        raise CastError("封装失败：" + (stderr or "ffmpeg 退出"))
                    raise CastError("封装失败：" + (stderr or "没有生成第一个分片"))
                await asyncio.sleep(0.2)
            raise CastError("封装超时，请稍后重试")
        except asyncio.CancelledError:
            self._drop_session(key, session)
            raise
        except CastError:
            self._drop_session(key, session)
            raise

    @staticmethod
    def _segment_number(name: str) -> int:
        match = re.fullmatch(r"seg(\d+)\.(?:ts|m4s)", name)
        return int(match.group(1)) if match else 0

    @staticmethod
    def _segment_signature(path: Path) -> tuple[int, int] | None:
        try:
            stat = path.stat()
        except OSError:
            return None
        if not path.is_file() or stat.st_size <= 0:
            return None
        return stat.st_size, stat.st_mtime_ns

    async def _recover_segment_session(self, key: str, name: str, session: dict[str, Any]) -> dict[str, Any]:
        """Respawn one failed capture without removing its generated playlist."""
        async with self._lock:
            current = self._sessions.get(key)
            if current is not session:
                return current or session
            recoveries = int(session.get("segmentRecoveries") or 0)
            if recoveries >= MAX_SEGMENT_RECOVERIES:
                raise CastSegmentError("分片封装失败，请稍后重试", status_code=503, code="cast_segment_failed")

            bvid, cid, qn = parse_key(key)
            # Stop only the child process.  Its playlist and completed segments
            # remain available while the replacement process is starting.
            self._stop(session, remove_workdir=False)
            try:
                replacement = await self._spawn(
                    bvid,
                    cid,
                    qn,
                    key,
                    ep_id=int(session.get("epId") or 0),
                    bangumi=bool(session.get("bangumi")),
                    video_candidate_index=int(session.get("videoCandidateIndex") or 0),
                    workdir=Path(session["dir"]),
                    preserve_workdir=True,
                    start_number=self._segment_number(name),
                )
            except Exception:
                # Keep the old session record and its files for a subsequent
                # retry or close_all cleanup.  Do not turn a spawn failure into
                # destructive playlist loss.
                session["segmentRecoveries"] = recoveries + 1
                raise
            replacement["segmentRecoveries"] = recoveries + 1
            self._sessions[key] = replacement
            return replacement

    async def wait_segment(self, key: str, name: str, timeout: float | None = None) -> Path:
        """Wait briefly for a complete segment and recover a dead capture once."""
        session = self.get(key)
        if not session:
            raise CastSegmentError("投屏会话已结束，请重新点击投屏", status_code=404, code="cast_expired")

        timeout = SEGMENT_WAIT_TIMEOUT if timeout is None else timeout
        deadline = time.monotonic() + max(0.0, timeout)
        previous: tuple[int, int] | None = None
        stable_polls = 0
        while True:
            path = Path(session["dir"]) / name
            signature = self._segment_signature(path)
            try:
                returncode = session["proc"].poll()
            except AttributeError, OSError, ValueError:
                returncode = None

            if signature is not None:
                if signature == previous:
                    stable_polls += 1
                else:
                    stable_polls = 0
                previous = signature
                # A cleanly exited process has closed all output files.  While
                # running, require one unchanged stat sample to avoid serving a
                # file while ffmpeg is still extending it.
                if returncode == 0 or (returncode is None and stable_polls >= SEGMENT_STABLE_POLLS):
                    return path

            if returncode is not None and returncode != 0:
                if not session.get("videoCandidates"):
                    raise CastSegmentError("分片封装失败，请稍后重试", status_code=503, code="cast_segment_failed")
                try:
                    session = await self._recover_segment_session(key, name, session)
                except CastSegmentError:
                    raise
                except Exception as exc:
                    raise CastSegmentError(
                        f"分片封装失败：{self._stderr_text(session) or exc}",
                        status_code=503,
                        code="cast_segment_failed",
                    ) from exc
                previous = None
                stable_polls = 0
                deadline = time.monotonic() + max(0.0, timeout)
                continue

            if time.monotonic() >= deadline:
                if returncode is None:
                    raise CastSegmentError("分片还没生成，请稍后重试", status_code=404, code="cast_no_segment")
                raise CastSegmentError("分片封装失败，请稍后重试", status_code=503, code="cast_segment_failed")
            await asyncio.sleep(min(SEGMENT_POLL_INTERVAL, max(0.0, deadline - time.monotonic())))

    def close_all(self) -> None:
        for key in list(self._sessions):
            self._stop(self._sessions.pop(key))
