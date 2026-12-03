from __future__ import annotations

import hashlib
import os
import tarfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from . import fastdl

Progress = Callable[[float, str], None]


GH_MIRRORS: tuple[str, ...] = (
    "https://bequiet.pages.dev/fonts/",
    "https://fastgit.cc/",
    "https://ghproxy.cfd/",
    "https://cdn.akaere.online/",
    "https://gh-proxy.com/",
    "https://ghproxy.net/",
    "https://ghfast.top/",
    "https://ghproxy.cc/",
)


PROXY_ENV = "BILIDOCK_GH_PROXY"

DATA_DIR_ENV = "BILIDOCK_DATA_DIR"

_CHUNK = 256 * 1024
_TIMEOUT = httpx.Timeout(60.0, connect=30.0)
_MIRROR_MODES = frozenset({"", "auto"})
_DIRECT_MODES = frozenset({"off", "direct", "none", "no"})


class ModelError(RuntimeError):
    pass


@dataclass(frozen=True)
class LocalModel:
    id: str
    label: str
    langs: tuple[str, ...]
    size_mb: int
    url: str
    note: str = ""
    size_bytes: int = 0
    sha256: str = ""


_RELEASE_BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"

CATALOG: list[LocalModel] = [
    LocalModel(
        id="sensevoice",
        label="SenseVoice Small（中英日韩粤）",
        langs=("zh", "en", "ja", "ko", "yue"),
        size_mb=1000,
        url=_RELEASE_BASE + "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2",
        size_bytes=1047870769,
        sha256="f6b2a72ebcb1ac7a764d4cfccd886e6bcb2a95c4657c2199d0ba95ed4b9ea71a",
        note="多语言首选，自带标点；归档里同时含 fp32 与 int8 两套权重（约 1 GB）",
    ),
    LocalModel(
        id="paraformer",
        label="Paraformer 中文",
        langs=("zh",),
        size_mb=223,
        url=_RELEASE_BASE + "sherpa-onnx-paraformer-zh-2023-09-14.tar.bz2",
        size_bytes=234051698,
        sha256="9c49fd9c6fb63de8e18c1054cf3d100f804741b7e608e187923cd8ff09fa9f03",
        note="纯中文，体积小、速度快，适合只做中文视频",
    ),
    LocalModel(
        id="streaming-zipformer",
        label="Streaming Zipformer 中英双语",
        langs=("zh", "en"),
        size_mb=488,
        url=_RELEASE_BASE + "sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20.tar.bz2",
        size_bytes=511274346,
        sha256="27ffbd9ee24ad186d99acc2f6354d7992b27bcab490812510665fa8f9389c5f8",
        note="流式（transducer）模型，可边收边识别；离线任务按流式接口分块喂入",
    ),
    LocalModel(
        id="zipformer-en",
        label="Zipformer 英文",
        langs=("en",),
        size_mb=293,
        url=_RELEASE_BASE + "sherpa-onnx-zipformer-en-2023-06-26.tar.bz2",
        size_bytes=307666046,
        sha256="652181d80dfe0e8e0659cf32036d1d6ef56fa2f1ab5b35c54d0cee8a663e8954",
        note="纯英文小模型，LibriSpeech 训练，英文播客够用",
    ),
]

_BY_ID = {item.id: item for item in CATALOG}


def get_model(model_id: str) -> LocalModel:

    key = (model_id or "").strip()
    model = _BY_ID.get(key)
    if model is None:
        known = "、".join(sorted(_BY_ID))
        raise ModelError(f"未知的本地 ASR 模型：{key or '(空)'}（可选：{known}）")
    return model


def _is_github(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return parts.scheme in ("http", "https") and (host == "github.com" or host.endswith(".github.com"))


def _resolve_mode(proxy: str | None) -> str:
    if proxy is not None and str(proxy).strip():
        return str(proxy).strip()
    return (os.environ.get(PROXY_ENV) or "").strip()


def resolve_gh_url(url: str, proxy: str = "") -> list[str]:

    url = (url or "").strip()
    if not url:
        raise ModelError("URL 不能为空")
    if not _is_github(url):
        return [url]
    mode = _resolve_mode(proxy)
    key = mode.lower()
    if key in _DIRECT_MODES:
        return [url]
    if key in _MIRROR_MODES:
        return [*(mirror + url for mirror in GH_MIRRORS), url]
    prefix = mode if mode.endswith("/") else mode + "/"
    return [prefix + url, url]


def _client_factory() -> httpx.Client:

    return httpx.Client(
        follow_redirects=True,
        timeout=_TIMEOUT,
        headers={"User-Agent": "BiliDock-ModelDownloader/1.0"},
    )


def _as_int(value: object) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


def _short_url(url: str) -> str:
    return url if len(url) <= 120 else url[:117] + "…"


def _brief(exc: BaseException) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    return text if len(text) <= 160 else text[:157] + "…"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stream_to_file(
    candidate: str,
    dest: Path,
    *,
    progress: Progress | None,
    expected_sha256: str = "",
) -> None:
    part = dest.with_name(dest.name + ".part")
    part.unlink(missing_ok=True)
    try:
        with _client_factory() as client, client.stream("GET", candidate) as response:
            if response.status_code != 200:
                raise ModelError(f"HTTP {response.status_code}")
            expected = _as_int(response.headers.get("content-length"))
            done = 0
            with part.open("wb") as handle:
                for chunk in response.iter_bytes(_CHUNK):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    done += len(chunk)
                    if progress and expected > 0:
                        fraction = min(0.99, done / expected)
                        progress(
                            fraction,
                            f"下载中 {fraction * 100:.0f}%（{done / 1048576:.1f}/{expected / 1048576:.1f} MB）",
                        )
            if done <= 0:
                raise ModelError("响应内容为空")
            if expected > 0 and done != expected:
                raise ModelError(f"连接中断（{done}/{expected} 字节）")
        part.replace(dest)
    except Exception:
        part.unlink(missing_ok=True)
        raise
    want = (expected_sha256 or "").strip().lower()
    if want:
        actual = _sha256(dest)
        if actual != want:
            dest.unlink(missing_ok=True)
            raise ModelError(f"sha256 校验失败（实际 {actual[:16]}…，期望 {want[:16]}…）")
    if progress:
        try:
            size_mb = dest.stat().st_size / 1048576
        except OSError:
            size_mb = 0.0
        progress(1.0, f"下载完成（{size_mb:.1f} MB）")


def download(
    url: str,
    dest: Path,
    *,
    progress: Progress | None = None,
    proxy: str = "",
    expected_size: int | None = None,
    expected_sha256: str = "",
) -> Path:

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        size = dest.stat().st_size
        hash_ok = not expected_sha256 or _sha256(dest) == expected_sha256.strip().lower()
        if size > 0 and hash_ok and (expected_size is None or size == expected_size):
            if progress:
                progress(1.0, "文件已存在，跳过下载")
            return dest
        dest.unlink(missing_ok=True)

    candidates = resolve_gh_url(url, proxy)
    total = len(candidates)
    errors: list[str] = []
    for index, candidate in enumerate(candidates, 1):
        if progress:
            channel = "直连 GitHub" if index == total and total > 1 else f"加速通道 {index}/{total}"
            progress(0.0, f"{channel}：连接中…")
        try:
            _stream_to_file(candidate, dest, progress=progress, expected_sha256=expected_sha256)
            return dest
        except Exception as exc:
            errors.append(f"{_short_url(candidate)} → {_brief(exc)}")
            if progress and total > 1:
                progress(0.0, f"加速通道 {index}/{total} 失败，换下一个…")
    detail = "；".join(errors)
    raise ModelError(f"模型下载失败（已尝试 {total} 个地址）：{detail}")


def download_fast(
    url: str,
    dest: Path,
    *,
    progress: Progress | None = None,
    proxy: str = "",
    expected_size: int | None = None,
    expected_sha256: str = "",
    threads: int | None = None,
    lanes: int | None = None,
) -> Path:

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        size = dest.stat().st_size
        hash_ok = not expected_sha256 or _sha256(dest) == expected_sha256.strip().lower()
        if size > 0 and hash_ok and (expected_size is None or size == expected_size):
            if progress:
                progress(1.0, "文件已存在，跳过下载")
            return dest
        dest.unlink(missing_ok=True)

    mode = _resolve_mode(proxy or None)
    prefixes = GH_MIRRORS if mode in _MIRROR_MODES else ()
    if mode and mode not in _MIRROR_MODES and mode not in _DIRECT_MODES:
        prefixes = (mode if mode.endswith("/") else mode + "/",)

    try:
        report = fastdl.download_parallel(
            url,
            dest,
            progress=progress,
            mirror_prefixes=prefixes,
            threads=threads or fastdl.env_threads(),
            lanes=lanes or fastdl.env_lanes(),
            expected_sha256=expected_sha256,
            expected_size=expected_size or 0,
        )
    except Exception:
        fastdl.cleanup_parts(dest)
        if progress:
            progress(0.0, "高速通道失败，退回顺序镜像下载…")
        return download(
            url,
            dest,
            progress=progress,
            proxy=proxy,
            expected_size=expected_size,
            expected_sha256=expected_sha256,
        )

    if expected_size and report.bytes_total and report.bytes_total != expected_size:
        raise ModelError(f"下载大小不符（{report.bytes_total}/{expected_size} 字节）")
    if progress:
        progress(1.0, f"下载完成（{report.bytes_total / 1048576:.1f} MB，{report.channel}）")
    return dest


def _default_data_dir() -> Path:

    root = Path("/data")
    try:
        if root.is_dir() and os.access(root, os.W_OK):
            return root
    except OSError:
        pass
    return Path("./data")


def models_root(data_dir: str | Path | None = None) -> Path:

    if data_dir is not None:
        base = Path(data_dir).expanduser()
    else:
        raw = (os.environ.get(DATA_DIR_ENV) or "").strip()
        base = Path(raw).expanduser() if raw else _default_data_dir()
    return base / "models" / "asr"


def model_dir(model_id: str, data_dir: str | Path | None = None) -> Path:

    return models_root(data_dir) / (model_id or "").strip()


def lookup_model_dir(model_id: str, data_dir: str | Path | None = None) -> Path | None:

    root = model_dir(model_id, data_dir)
    if not root.is_dir():
        return None
    for marker in sorted(root.rglob("tokens.txt")):
        parent = marker.parent
        if any(parent.glob("*.onnx")):
            return parent
    return None


def is_model_ready(model_id: str, data_dir: str | Path | None = None) -> bool:

    return lookup_model_dir(model_id, data_dir) is not None


def _archive_name(url: str) -> str:
    name = urlsplit(url).path.rsplit("/", 1)[-1]
    return name or "model.tar.bz2"


def _check_member(member: tarfile.TarInfo, base: Path) -> None:
    name = (member.name or "").replace("\\", "/")
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        raise ModelError(f"压缩包含绝对路径条目，已拒绝：{member.name}")
    target = (base / name).resolve()
    if target != base and base not in target.parents:
        raise ModelError(f"压缩包含路径穿越条目，已拒绝：{member.name}")
    if member.issym() or member.islnk():
        link = (target.parent / (member.linkname or "")).resolve()
        if link != base and base not in link.parents:
            raise ModelError(f"压缩包含越界软链接，已拒绝：{member.name} -> {member.linkname}")


def extract_archive(archive: Path, dest: Path) -> Path:

    archive = Path(archive)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    base = dest.resolve()
    with tarfile.open(archive, "r:bz2") as handle:
        for member in handle.getmembers():
            _check_member(member, base)
        handle.extractall(base, filter="data")
    for marker in sorted(base.rglob("tokens.txt")):
        if any(marker.parent.glob("*.onnx")):
            return marker.parent
    subdirs = [item for item in base.iterdir() if item.is_dir()]
    return subdirs[0] if len(subdirs) == 1 else base


def _scaled(progress: Progress | None, low: float, high: float) -> Progress | None:
    if progress is None:
        return None

    def report(fraction: float, message: str) -> None:
        value = max(0.0, min(1.0, float(fraction)))
        progress(low + (high - low) * value, message)

    return report


def ensure_model(model_id: str, *, progress: Progress | None = None, data_dir: str | Path | None = None) -> Path:

    model = get_model(model_id)
    ready = lookup_model_dir(model.id, data_dir)
    if ready is not None:
        if progress:
            progress(1.0, f"模型已就绪：{model.label}")
        return ready
    root = model_dir(model.id, data_dir)
    root.mkdir(parents=True, exist_ok=True)
    archive = root / _archive_name(model.url)
    download_fast(
        model.url,
        archive,
        progress=_scaled(progress, 0.0, 0.85),
        expected_size=model.size_bytes or None,
        expected_sha256=model.sha256,
    )
    if progress:
        progress(0.88, "正在解压模型…")
    try:
        extracted = extract_archive(archive, root)
    except Exception:
        archive.unlink(missing_ok=True)
        raise
    archive.unlink(missing_ok=True)
    if progress:
        progress(1.0, f"模型就绪：{model.label}")
    return extracted


__all__ = [
    "CATALOG",
    "DATA_DIR_ENV",
    "GH_MIRRORS",
    "PROXY_ENV",
    "LocalModel",
    "ModelError",
    "download",
    "ensure_model",
    "extract_archive",
    "get_model",
    "is_model_ready",
    "lookup_model_dir",
    "model_dir",
    "models_root",
    "resolve_gh_url",
]
