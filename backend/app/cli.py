from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import httpx

BV_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
DEFAULT_API = os.environ.get("BILIDOCK_URL", "http://127.0.0.1:8080").rstrip("/")


def _client(args: argparse.Namespace) -> httpx.Client:
    token = str(getattr(args, "token", "") or os.environ.get("BILIDOCK_APP_TOKEN", "") or "").strip()
    if not token:
        data_dir = Path(os.environ.get("BILIDOCK_DATA_DIR", "./data"))
        token_file = data_dir / "app.token"
        try:
            token = token_file.read_text(encoding="utf-8").strip()
        except OSError:
            token = ""
    headers = {"X-BiliDock-App-Token": token} if token else None
    return httpx.Client(
        base_url=args.api.rstrip("/"),
        timeout=httpx.Timeout(60.0, connect=15.0),
        headers=headers,
    )


def _error(response: httpx.Response) -> str:
    try:
        payload = response.json()
        return (payload.get("error") or {}).get("message") or response.text[:300]
    except Exception:
        return response.text[:300] or f"HTTP {response.status_code}"


def _get(client: httpx.Client, path: str, params: dict[str, Any] | None = None) -> Any:
    response = client.get(path, params=params)
    if response.status_code >= 400:
        raise SystemExit(f"错误：{_error(response)}")
    return response.json()


def _post(client: httpx.Client, path: str, payload: dict[str, Any]) -> Any:
    response = client.post(path, json=payload)
    if response.status_code >= 400:
        raise SystemExit(f"错误：{_error(response)}")
    return response.json()


def _resolve(client: httpx.Client, target: str) -> dict[str, Any]:
    match = BV_RE.search(target)
    if match:
        return {"type": "video", "bvid": match.group(1)}
    if target.startswith(("http://", "https://")):
        return _get(client, "/api/resolve", {"url": target})
    if target.isdigit():
        return {"type": "user", "mid": int(target)}
    raise SystemExit("无法识别的目标：请提供 BV 号、B 站链接或数字 ID")


def _video_context(client: httpx.Client, target: str, page: int = 1) -> dict[str, Any]:
    resolved = _resolve(client, target)
    if resolved.get("type") != "video":
        raise SystemExit(f"该目标不是视频（{resolved.get('type')}）")
    detail = _get(client, f"/api/video/{resolved['bvid']}", {"p": page})
    return detail


def _print(data: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _wait_job(client: httpx.Client, path: str, *, timeout: float, quiet: bool) -> dict[str, Any]:
    last = None
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = _get(client, path)
        status = job.get("status")
        progress = float(job.get("progress") or 0)
        stage = job.get("stage") or ""
        message = job.get("message") or ""
        key = (status, stage, message, round(progress, 2))
        if key != last and not quiet:
            print(f"[{progress * 100:5.1f}%] {status} {stage} {message}".rstrip(), file=sys.stderr)
            last = key
        if status in ("done", "error", "cancelled"):
            if status != "done":
                raise SystemExit(f"任务失败：{message or job.get('error') or status}")
            return job
        time.sleep(1.0)
    raise SystemExit("任务超时")


def _safe_name(name: str) -> str:
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .")
    return (text or "bilidock")[:120]


def _download_file(client: httpx.Client, url: str, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    with client.stream("GET", url) as response:
        if response.status_code >= 400:
            raise SystemExit(f"下载失败：{_error(response)}")
        with out.open("wb") as fh:
            for chunk in response.iter_bytes(1024 * 256):
                fh.write(chunk)
    return out


def cmd_health(args: argparse.Namespace) -> None:
    with _client(args) as client:
        _print(_get(client, "/api/health"), args.json)


def cmd_search(args: argparse.Namespace) -> None:
    with _client(args) as client:
        data = _get(
            client,
            "/api/search",
            {"q": args.keyword, "type": args.type, "page": args.page, "order": args.order},
        )
    if args.json:
        _print(data, True)
        return
    for item in data.get("items", []):
        title = item.get("title") or item.get("name")
        ident = item.get("bvid") or item.get("mid") or item.get("roomId") or item.get("seasonId")
        print(f"{ident}\t{title}")
    print(f"共 {data.get('total', 0)} 条，第 {data.get('page', 1)} 页", file=sys.stderr)


def cmd_info(args: argparse.Namespace) -> None:
    with _client(args) as client:
        detail = _video_context(client, args.target, args.page)
    if args.json:
        _print(detail, True)
        return
    print(f"{detail['title']}")
    print(f"BV: {detail['bvid']}  aid: {detail.get('aid')}  cid: {detail.get('cid')}")
    print(f"UP: {detail['owner']['name']} ({detail['owner']['mid']})")
    print(f"时长: {detail.get('duration')}s  播放: {detail['stat'].get('view')}  弹幕: {detail['stat'].get('danmaku')}")
    print(f"简介: {(detail.get('desc') or '').strip()[:300]}")


def cmd_formats(args: argparse.Namespace) -> None:
    with _client(args) as client:
        detail = _video_context(client, args.target, args.page)
        data = _get(
            client,
            f"/api/video/{detail['bvid']}/formats",
            {"cid": detail["cid"], "qn": args.qn},
        )
    if args.json:
        _print(data, True)
        return
    print("视频流：")
    for stream in data.get("videos", []):
        print(
            f"  qn={stream['id']:<5} {stream.get('label') or '':<12} {stream.get('codecs', ''):<22} "
            f"{stream.get('width')}x{stream.get('height')} {stream.get('bandwidth', 0) // 1000} kbps"
        )
    print("音频流：")
    for stream in data.get("audios", []):
        print(f"  id={stream['id']:<6} {stream.get('label') or '':<12} {stream.get('bandwidth', 0) // 1000} kbps")
    print(f"推荐：video={data['recommended']['video']} audio={data['recommended']['audio']}  DASH={data['dash']}")


def cmd_download(args: argparse.Namespace) -> None:
    with _client(args) as client:
        detail = _video_context(client, args.target, args.page)
        payload = {
            "bvid": detail["bvid"],
            "cid": detail["cid"],
            "qn": args.qn,
            "audioQn": args.audio_qn,
            "type": args.type,
            "title": detail["title"],
            "page": args.page,
        }
        job = _post(client, "/api/download/jobs", payload)
        if not args.wait:
            _print(job, args.json)
            return
        done = _wait_job(client, f"/api/download/jobs/{job['id']}", timeout=args.timeout, quiet=args.quiet)
        result = done.get("result") or {}
        url = done.get("downloadUrl") or f"/api/download/jobs/{job['id']}/file"
        out = (
            Path(args.out).expanduser()
            if args.out
            else Path(_safe_name(result.get("filename") or f"{detail['bvid']}.mp4"))
        )
        if out.is_dir():
            out = out / _safe_name(result.get("filename") or out.name)
        _download_file(client, url, out)
        print(str(out))
        if args.json:
            _print({**done, "savedTo": str(out)}, True)


def cmd_asr(args: argparse.Namespace) -> None:
    with _client(args) as client:
        if args.upload:
            path = Path(args.upload).expanduser()
            if not path.exists():
                raise SystemExit(f"文件不存在：{path}")
            with path.open("rb") as fh:
                response = client.post(
                    "/api/asr/upload",
                    files={"file": (path.name, fh, "application/octet-stream")},
                    data={
                        "title": args.title or path.stem,
                        "language": args.language,
                        "model": args.model,
                        "translateTo": args.translate_to or "",
                        "summary": "1" if args.summary else "0",
                    },
                )
            if response.status_code >= 400:
                raise SystemExit(f"错误：{_error(response)}")
            job = response.json()
        else:
            detail = _video_context(client, args.target)
            job = _post(
                client,
                "/api/asr/jobs",
                {
                    "bvid": detail["bvid"],
                    "cid": detail["cid"],
                    "aid": detail.get("aid") or 0,
                    "title": detail["title"],
                    "duration": detail.get("duration") or 0,
                    "language": args.language,
                    "model": args.model,
                    "translateTo": args.translate_to or "",
                    "summary": args.summary,
                },
            )
        done = _wait_job(client, f"/api/asr/jobs/{job['id']}", timeout=args.timeout, quiet=args.quiet)
    result = done.get("result") or {}
    if args.json:
        _print(done, True)
    else:
        print(
            f"语言：{result.get('language')}  时长：{result.get('duration')}s  片段：{result.get('segmentCount')}",
            file=sys.stderr,
        )
        for seg in result.get("segments") or []:
            print(f"[{seg['start']:7.2f}-{seg['end']:7.2f}] {seg['text']}")
        if result.get("summary"):
            print("\n摘要：" + (result["summary"].get("summary") or ""))
    if args.srt:
        out = Path(args.srt).expanduser()
        data = done.get("result") or {}
        srt_url = (data.get("subtitleUrls") or {}).get("srt") or f"/api/asr/jobs/{job['id']}/subtitle?format=srt"
        with _client(args) as client:
            _download_file(client, srt_url, out)
        print(f"字幕已保存：{out}", file=sys.stderr)


def cmd_transcript(args: argparse.Namespace) -> None:
    with _client(args) as client:
        job = _get(client, f"/api/asr/jobs/{args.job_id}")
        if job.get("status") != "done":
            raise SystemExit("任务尚未完成")
        result = job.get("result") or {}
        if args.format == "json":
            _print(result, True)
        else:
            url = (result.get("subtitleUrls") or {}).get(args.format)
            if not url:
                raise SystemExit("没有该格式的字幕")
            response = client.get(url)
            text = response.text
            if args.out:
                Path(args.out).expanduser().write_text(text, encoding="utf-8")
                print(str(Path(args.out).expanduser()))
            else:
                print(text)


def cmd_jobs(args: argparse.Namespace) -> None:
    with _client(args) as client:
        path = "/api/asr/jobs" if args.kind == "asr" else "/api/download/jobs"
        _print(_get(client, path), args.json)


def cmd_playlist(args: argparse.Namespace) -> None:
    with _client(args) as client:
        data = _get(
            client,
            f"/api/playlist/{args.kind}/{args.id}",
            {"mid": args.mid, "page": args.page},
        )
    if args.json:
        _print(data, True)
        return
    print(f"{data.get('title')}（{data.get('count')}）")
    for item in data.get("items", []):
        print(f"{item.get('bvid')}\t{item.get('title')}")


def cmd_live(args: argparse.Namespace) -> None:
    with _client(args) as client:
        _print(_get(client, f"/api/live/{args.room_id}"), args.json)


def cmd_resolve(args: argparse.Namespace) -> None:
    with _client(args) as client:
        _print(_get(client, "/api/resolve", {"url": args.url}), args.json)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bilidock", description="BiliDock CLI / agent client")
    parser.add_argument("--api", default=DEFAULT_API, help=f"BiliDock API 地址（默认 {DEFAULT_API}）")
    parser.add_argument("--json", action="store_true", help="输出 JSON（便于脚本/Agent 解析）")
    parser.add_argument("--quiet", action="store_true", help="不打印任务进度")
    parser.add_argument(
        "--token",
        default=os.environ.get("BILIDOCK_APP_TOKEN", ""),
        help="应用令牌；默认读取 BILIDOCK_APP_TOKEN 或 data/app.token",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("health", help="服务与 ASR 引擎状态")
    p.set_defaults(func=cmd_health)

    p = sub.add_parser("search", help="搜索视频/UP主/直播/番剧/专栏/话题")
    p.add_argument("keyword")
    p.add_argument(
        "--type",
        default="video",
        choices=["video", "user", "channel", "live", "bangumi", "album", "movie", "article", "topic"],
    )
    p.add_argument("--page", type=int, default=1)
    p.add_argument("--order", default="")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("info", help="视频详情")
    p.add_argument("target", help="BV 号或链接")
    p.add_argument("--page", type=int, default=1)
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("formats", help="列出所有清晰度/音轨")
    p.add_argument("target")
    p.add_argument("--page", type=int, default=1)
    p.add_argument("--qn", type=int, default=120)
    p.set_defaults(func=cmd_formats)

    p = sub.add_parser("download", help="下载视频或音频（服务端 ffmpeg 合并）")
    p.add_argument("target")
    p.add_argument("--page", type=int, default=1)
    p.add_argument("--qn", type=int, default=120)
    p.add_argument("--audio-qn", type=int, default=0)
    p.add_argument("--type", choices=["video", "audio"], default="video")
    p.add_argument("--out", default="")
    p.add_argument("--wait", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--timeout", type=float, default=3600)
    p.set_defaults(func=cmd_download)

    p = sub.add_parser("asr", help="音频转写 / 字幕")
    p.add_argument("target", nargs="?", default="", help="BV 号或链接")
    p.add_argument("--upload", default="", help="改为转写本地音视频文件")
    p.add_argument("--title", default="")
    p.add_argument("--language", default="auto", choices=["auto", "zh", "en", "ja", "ko"])
    p.add_argument("--model", default="")
    p.add_argument("--translate-to", default="", choices=["", "zh", "en", "ja", "ko"])
    p.add_argument("--summary", action="store_true")
    p.add_argument("--srt", default="", help="保存 SRT 的路径")
    p.add_argument("--timeout", type=float, default=7200)
    p.set_defaults(func=cmd_asr)

    p = sub.add_parser("transcript", help="读取已完成的转写")
    p.add_argument("job_id")
    p.add_argument("--format", default="txt", choices=["txt", "srt", "vtt", "ass", "json"])
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_transcript)

    p = sub.add_parser("jobs", help="任务列表")
    p.add_argument("--kind", default="asr", choices=["asr", "download"])
    p.set_defaults(func=cmd_jobs)

    p = sub.add_parser("playlist", help="合集/系列/收藏夹")
    p.add_argument("kind", choices=["season", "series", "fav"])
    p.add_argument("id", type=int)
    p.add_argument("--mid", type=int, default=0)
    p.add_argument("--page", type=int, default=1)
    p.set_defaults(func=cmd_playlist)

    p = sub.add_parser("live", help="直播间信息")
    p.add_argument("room_id", type=int)
    p.set_defaults(func=cmd_live)

    p = sub.add_parser("resolve", help="解析 B 站链接")
    p.add_argument("url")
    p.set_defaults(func=cmd_resolve)

    for child in sub.choices.values():
        child.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="输出 JSON")
        child.add_argument("--quiet", action="store_true", default=argparse.SUPPRESS, help="不打印进度")
        child.add_argument("--api", default=argparse.SUPPRESS, help="API 地址")
        child.add_argument("--token", default=argparse.SUPPRESS, help="应用令牌")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "target", "").startswith("http") and args.command == "asr":
        pass
    try:
        args.func(args)
    except httpx.HTTPError as exc:
        print(f"网络错误：{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
