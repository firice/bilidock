from __future__ import annotations

import asyncio
import shutil
import subprocess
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


class CastError(RuntimeError):
    pass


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
            if durl and (durl[0] or {}).get("url"):
                return {"durl": durl, "isPreview": bool(data.get("isPreview")), "preview": True}
            raise CastError("这个视频没有可投屏的音视频流")
        return data

    async def options(self, bvid: str, cid: int, ep_id: int = 0, bangumi: bool = False) -> dict[str, Any]:
        data = await self._playurl(bvid, cid, ep_id=ep_id, bangumi=bangumi)
        if data.get("durl"):
            item = data["durl"][0] or {}
            raw = str(item.get("rawUrl") or item.get("url") or "")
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

    async def _spawn(
        self, bvid: str, cid: int, qn: int, key: str, ep_id: int = 0, bangumi: bool = False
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
            video_url = str(chosen.get("rawUrl") or chosen.get("url") or "")
            audio_url = str(audio.get("rawUrl") or audio.get("baseUrl") or audio.get("url") or "")
            duration = int(data.get("duration") or 0)
        else:
            qualities = build_qualities(data.get("dash") or {}, data.get("support_formats") or [])
            chosen = choose_quality(qualities, qn)
            audios = (data.get("dash") or {}).get("audio") or []
            if not audios:
                raise CastError("没有可用的音轨")
            audio = max(audios, key=lambda a: int(a.get("id") or 0))
            dash = data.get("dash") or {}
            duration = int(dash.get("duration") or 0) or int(data.get("timelength") or 0) // 1000
            video_url = chosen["url"]
            audio_url = str(audio.get("baseUrl") or audio.get("base_url") or "")
        workdir = self._root / key
        if workdir.exists():
            shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(parents=True, exist_ok=True)
        headers = f"Referer: https://www.bilibili.com/\r\nUser-Agent: {self.settings.user_agent}\r\nOrigin: https://www.bilibili.com\r\n"
        out = workdir / "index.m3u8"
        cmd = [
            self.settings.ffmpeg_bin,
            "-y",
            "-loglevel",
            "error",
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
            "-http_seekable",
            "0",
            "-headers",
            headers,
            "-i",
            video_url,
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
            "-http_seekable",
            "0",
            "-headers",
            headers,
            "-i",
            audio_url,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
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
            "-hls_segment_filename",
            str(workdir / "seg%05d.ts"),
            str(out),
        ]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except OSError as exc:
            shutil.rmtree(workdir, ignore_errors=True)
            raise CastError(f"无法启动 ffmpeg（{self.settings.ffmpeg_bin}）：{exc}") from exc
        return {
            "key": key,
            "dir": workdir,
            "proc": proc,
            "qn": chosen["qn"],
            "label": chosen["label"],
            "codec": chosen["codec"],
            "duration": duration,
            "createdAt": time.time(),
            "usedAt": time.time(),
        }

    def _stop(self, session: dict[str, Any]) -> None:
        proc = session.get("proc")
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired, OSError, ValueError:
                pass
        stderr = getattr(proc, "stderr", None) if proc else None
        if stderr is not None:
            try:
                stderr.close()
            except OSError, ValueError:
                pass
        workdir = session.get("dir")
        if workdir:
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
        deadline = time.time() + timeout
        while time.time() < deadline:
            if playlist.exists() and (session["dir"] / "seg00000.ts").exists():
                return playlist
            if session["proc"].poll() is not None:
                if not playlist.exists():
                    stderr = b""
                    try:
                        stderr = session["proc"].stderr.read() if session["proc"].stderr else b""
                    except OSError, ValueError:
                        stderr = b""
                    raise CastError("封装失败：" + (stderr.decode("utf-8", "replace")[:200] or "ffmpeg 退出"))
                raise CastError("封装失败：没有生成第一个分片")
            await asyncio.sleep(0.2)
        raise CastError("封装超时，请稍后重试")

    def close_all(self) -> None:
        for key in list(self._sessions):
            self._stop(self._sessions.pop(key))
