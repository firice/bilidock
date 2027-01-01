from __future__ import annotations

import io
import tarfile
import types
from pathlib import Path

import httpx
import pytest

from app.asr import local_sherpa, models

RELEASE_BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
SAMPLE_URL = RELEASE_BASE + "sherpa-onnx-paraformer-zh-2023-09-14.tar.bz2"


@pytest.fixture(autouse=True)
def _clean_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:

    monkeypatch.delenv(models.PROXY_ENV, raising=False)


def _client_with(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def _use_transport(monkeypatch: pytest.MonkeyPatch, handler) -> list[int]:

    created: list[int] = []

    def factory() -> httpx.Client:
        created.append(1)
        return _client_with(handler)

    monkeypatch.setattr(models, "_client_factory", factory)
    return created


def _tar_bytes(members: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:bz2") as archive:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def test_resolve_gh_url_auto_puts_direct_last():
    candidates = models.resolve_gh_url(SAMPLE_URL)
    assert len(models.GH_MIRRORS) >= 3
    assert candidates == [*[mirror + SAMPLE_URL for mirror in models.GH_MIRRORS], SAMPLE_URL]
    assert candidates[-1] == SAMPLE_URL


def test_resolve_gh_url_auto_from_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(models.PROXY_ENV, "auto")
    assert models.resolve_gh_url(SAMPLE_URL) == models.resolve_gh_url(SAMPLE_URL, "auto")
    assert models.resolve_gh_url(SAMPLE_URL)[-1] == SAMPLE_URL


@pytest.mark.parametrize("mode", ["off", "direct", "OFF", "Direct"])
def test_resolve_gh_url_direct_modes(mode: str):
    assert models.resolve_gh_url(SAMPLE_URL, mode) == [SAMPLE_URL]


def test_resolve_gh_url_direct_from_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(models.PROXY_ENV, "off")
    assert models.resolve_gh_url(SAMPLE_URL) == [SAMPLE_URL]


@pytest.mark.parametrize(
    "prefix",
    ["https://ghfast.top/", "https://ghfast.top"],
)
def test_resolve_gh_url_custom_prefix(prefix: str):
    candidates = models.resolve_gh_url(SAMPLE_URL, prefix)
    assert candidates == ["https://ghfast.top/" + SAMPLE_URL, SAMPLE_URL]


def test_resolve_gh_url_custom_prefix_from_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(models.PROXY_ENV, "https://mirror.example")
    assert models.resolve_gh_url(SAMPLE_URL) == ["https://mirror.example/" + SAMPLE_URL, SAMPLE_URL]


def test_resolve_gh_url_non_github_is_untouched():
    other = "https://huggingface.co/csukuangfj/sherpa-onnx-x/resolve/main/model.tar.bz2"
    assert models.resolve_gh_url(other) == [other]
    assert models.resolve_gh_url(other, "off") == [other]
    assert models.resolve_gh_url(other, "https://ghfast.top/") == [other]


def test_download_falls_back_through_mirrors_to_direct(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    payload = b"sherpa-onnx-model-bytes" * 64
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if str(request.url) == SAMPLE_URL:
            return httpx.Response(200, content=payload)
        return httpx.Response(502, content=b"bad gateway")

    _use_transport(monkeypatch, handler)
    dest = tmp_path / "model.tar.bz2"
    stages: list[tuple[float, str]] = []
    result = models.download(SAMPLE_URL, dest, progress=lambda frac, msg: stages.append((frac, msg)))

    assert result == dest
    assert dest.read_bytes() == payload
    assert seen == [*[mirror + SAMPLE_URL for mirror in models.GH_MIRRORS], SAMPLE_URL]
    assert not dest.with_name(dest.name + ".part").exists()
    assert stages[0][0] == 0.0
    assert stages[-1][0] == pytest.approx(1.0)
    assert any("下载完成" in message for _, message in stages)


def test_download_retries_after_connection_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    payload = b"ok"
    attempts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        attempts.append(url)
        if url.startswith(models.GH_MIRRORS[0]):
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(200, content=payload)

    _use_transport(monkeypatch, handler)
    dest = tmp_path / "sub" / "model.bin"
    assert models.download(SAMPLE_URL, dest) == dest
    assert dest.read_bytes() == payload
    assert attempts[0] == models.GH_MIRRORS[0] + SAMPLE_URL
    assert attempts[1] == models.GH_MIRRORS[1] + SAMPLE_URL


def test_download_reports_every_candidate_on_total_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b"nope")

    _use_transport(monkeypatch, handler)
    dest = tmp_path / "model.tar.bz2"
    with pytest.raises(models.ModelError) as excinfo:
        models.download(SAMPLE_URL, dest)
    message = str(excinfo.value)
    assert "已尝试" in message
    for mirror in models.GH_MIRRORS:
        assert mirror in message
    assert SAMPLE_URL in message
    assert not dest.exists()
    assert not dest.with_name(dest.name + ".part").exists()


def test_download_skips_existing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    dest = tmp_path / "model.tar.bz2"
    dest.write_bytes(b"already-downloaded")
    calls = _use_transport(monkeypatch, lambda request: httpx.Response(200, content=b"fresh"))

    stages: list[tuple[float, str]] = []
    assert models.download(SAMPLE_URL, dest, progress=lambda f, m: stages.append((f, m))) == dest
    assert calls == []
    assert dest.read_bytes() == b"already-downloaded"
    assert stages == [(1.0, "文件已存在，跳过下载")]


def test_download_redownloads_when_size_mismatches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    dest = tmp_path / "model.tar.bz2"
    dest.write_bytes(b"truncated")
    payload = b"0123456789" * 10
    _use_transport(monkeypatch, lambda request: httpx.Response(200, content=payload))

    models.download(SAMPLE_URL, dest, expected_size=len(payload))

    assert dest.read_bytes() == payload


def test_extract_rejects_path_traversal(tmp_path: Path):
    archive = tmp_path / "evil.tar.bz2"
    archive.write_bytes(
        _tar_bytes(
            [
                ("sherpa-onnx-demo/tokens.txt", b"<blk> 0\n"),
                ("../evil.txt", b"pwned"),
            ]
        )
    )
    with pytest.raises(RuntimeError, match="路径穿越"):
        models.extract_archive(archive, tmp_path / "unpack")
    assert not (tmp_path / "evil.txt").exists()


def test_extract_rejects_absolute_path(tmp_path: Path):
    archive = tmp_path / "abs.tar.bz2"
    archive.write_bytes(_tar_bytes([("/tmp/bilidock-evil.txt", b"pwned")]))
    with pytest.raises(RuntimeError, match="绝对路径"):
        models.extract_archive(archive, tmp_path / "unpack")


def test_extract_returns_weight_directory(tmp_path: Path):
    archive = tmp_path / "good.tar.bz2"
    archive.write_bytes(
        _tar_bytes(
            [
                ("sherpa-onnx-paraformer-zh-2023-09-14/tokens.txt", b"<blk> 0\n"),
                ("sherpa-onnx-paraformer-zh-2023-09-14/model.onnx", b"onnx"),
                ("sherpa-onnx-paraformer-zh-2023-09-14/test_wavs/0.wav", b"wav"),
            ]
        )
    )
    root = models.extract_archive(archive, tmp_path / "unpack")
    assert root.name == "sherpa-onnx-paraformer-zh-2023-09-14"
    assert (root / "tokens.txt").is_file()


def test_catalog_entries_are_https_github_and_unique():
    ids = [model.id for model in models.CATALOG]
    assert len(ids) >= 4
    assert len(ids) == len(set(ids))
    for model in models.CATALOG:
        assert model.url.startswith("https://github.com/")
        assert "k2-fsa/sherpa-onnx/releases/download/" in model.url
        assert model.url.endswith(".tar.bz2")
        assert model.langs and model.label and model.note
        assert model.size_mb > 0
        assert models.get_model(model.id) is model


def test_catalog_covers_the_four_requested_models():
    ids = {model.id for model in models.CATALOG}
    assert {"sensevoice", "paraformer", "streaming-zipformer", "zipformer-en"} <= ids
    by_id = {model.id: model for model in models.CATALOG}
    assert by_id["sensevoice"].url.endswith("sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2")
    assert by_id["paraformer"].url.endswith("sherpa-onnx-paraformer-zh-2023-09-14.tar.bz2")
    assert by_id["streaming-zipformer"].url.endswith(
        "sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20.tar.bz2"
    )
    assert by_id["zipformer-en"].url.endswith("sherpa-onnx-zipformer-en-2023-06-26.tar.bz2")


def test_models_root_follows_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv(models.DATA_DIR_ENV, str(tmp_path / "data-home"))
    assert models.models_root() == tmp_path / "data-home" / "models" / "asr"
    assert models.model_dir("paraformer") == tmp_path / "data-home" / "models" / "asr" / "paraformer"
    monkeypatch.delenv(models.DATA_DIR_ENV)

    fallback = models.models_root()
    assert fallback.parent.name == "models"
    assert fallback.name == "asr"
    assert fallback.parent.parent == models._default_data_dir()


def test_ensure_model_downloads_extracts_and_caches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv(models.DATA_DIR_ENV, str(tmp_path))
    payload = _tar_bytes(
        [
            ("sherpa-onnx-paraformer-zh-2023-09-14/tokens.txt", b"<blk> 0\n"),
            ("sherpa-onnx-paraformer-zh-2023-09-14/model.onnx", b"onnx"),
        ]
    )
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, content=payload)

    created = _use_transport(monkeypatch, handler)

    monkeypatch.setattr(
        models,
        "download_fast",
        lambda url, dest, **kwargs: models.download(url, dest, expected_size=kwargs.get("expected_size")),
    )
    stages: list[tuple[float, str]] = []

    root = models.ensure_model("paraformer", progress=lambda f, m: stages.append((f, m)))

    expected = tmp_path / "models" / "asr" / "paraformer" / "sherpa-onnx-paraformer-zh-2023-09-14"
    assert root == expected
    assert (root / "model.onnx").is_file()
    assert (root / "tokens.txt").is_file()
    assert len(requests) == 1
    assert models.is_model_ready("paraformer")
    assert models.lookup_model_dir("paraformer") == expected
    assert stages[0][0] < 0.9
    assert stages[-1][0] == pytest.approx(1.0)

    assert not (tmp_path / "models" / "asr" / "paraformer" / "sherpa-onnx-paraformer-zh-2023-09-14.tar.bz2").exists()

    assert models.ensure_model("paraformer") == expected
    assert len(created) == 1


def test_unknown_model_id_raises():
    with pytest.raises(models.ModelError, match="未知的本地 ASR 模型"):
        models.ensure_model("whisper-large")


class _Settings:
    def __init__(self, data_dir: Path, asr_model: str = "small"):
        self.data_dir = data_dir
        self.asr_model = asr_model
        self.ffmpeg_bin = "ffmpeg"
        self.ffprobe_bin = "ffprobe"
        self.asr_compute_type = "auto"
        self.asr_workers = 1


def _fake_find_spec(monkeypatch: pytest.MonkeyPatch, found: bool) -> None:
    stub = types.SimpleNamespace(util=types.SimpleNamespace(find_spec=lambda name: object() if found else None))
    monkeypatch.setattr(local_sherpa, "importlib", stub)


def test_sherpa_maps_legacy_model_name(tmp_path: Path):
    assert local_sherpa.SherpaTranscriber(_Settings(tmp_path, "small")).model_name == "sensevoice"
    assert local_sherpa.SherpaTranscriber(_Settings(tmp_path, "paraformer")).model_name == "paraformer"
    assert local_sherpa.SherpaTranscriber(_Settings(tmp_path, "")).model_name == "sensevoice"


def test_sherpa_reports_missing_dependency(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _fake_find_spec(monkeypatch, found=False)
    available, message = local_sherpa.SherpaTranscriber(_Settings(tmp_path)).is_available()
    assert available is False
    assert "未安装 sherpa-onnx" in message


def test_sherpa_reports_missing_model_then_becomes_available(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _fake_find_spec(monkeypatch, found=True)
    monkeypatch.setattr(local_sherpa, "_has_ffmpeg", lambda settings: True)
    transcriber = local_sherpa.SherpaTranscriber(_Settings(tmp_path, "paraformer"))

    available, message = transcriber.is_available()
    assert available is False
    assert message.startswith("模型未下载：paraformer")
    assert "/api/asr/local-models/download" in message

    model_dir = tmp_path / "models" / "asr" / "paraformer" / "sherpa-onnx-paraformer-zh-2023-09-14"
    model_dir.mkdir(parents=True)
    (model_dir / "tokens.txt").write_text("<blk> 0\n", encoding="utf-8")
    (model_dir / "model.onnx").write_bytes(b"onnx")

    assert transcriber.is_available() == (True, "")
    assert transcriber._model_path("paraformer") == model_dir


def test_split_windows_keeps_full_windows_on_uniform_audio():
    rate = 1000
    samples = [0.5] * (100 * rate)
    assert local_sherpa._split_windows(samples, rate) == [
        (0, 30 * rate),
        (30 * rate, 60 * rate),
        (60 * rate, 90 * rate),
        (90 * rate, 100 * rate),
    ]


def test_split_windows_cuts_at_quiet_spot():
    rate = 1000
    samples = [0.5] * (40 * rate)
    for index in range(28 * rate, 28 * rate + 300):
        samples[index] = 0.0
    windows = local_sherpa._split_windows(samples, rate)
    assert windows[0] == (0, 28 * rate + 300)
    assert windows[1][0] == windows[0][1]
    assert windows[-1][1] == len(samples)


def test_split_windows_falls_back_when_chunk_too_short():
    rate = 1000
    samples = [0.5] * (10 * rate)
    for index in range(1, 101):
        samples[index] = 0.0
    windows = local_sherpa._split_windows(samples, rate, window=2.5)
    assert windows[0] == (0, 2500)


def test_split_windows_edge_cases():
    assert local_sherpa._split_windows([], 16000) == []
    assert local_sherpa._split_windows([0.1] * 1600, 16000) == [(0, 1600)]


def test_normalize_language():
    assert local_sherpa._normalize_language(None, "sensevoice") == "auto"
    assert local_sherpa._normalize_language("auto", "sensevoice") == "auto"
    assert local_sherpa._normalize_language("zh-CN", "sensevoice") == "zh"
    assert local_sherpa._normalize_language("English", "sensevoice") == "en"
    assert local_sherpa._normalize_language("ru", "sensevoice") == "auto"
    assert local_sherpa._normalize_language("ja", "zipformer-en") == "ja"


def test_model_files_picks_int8_and_transducer_parts(tmp_path: Path):
    offline = tmp_path / "offline"
    offline.mkdir()
    (offline / "tokens.txt").write_text("<blk> 0\n", encoding="utf-8")
    (offline / "model.onnx").write_bytes(b"fp32")
    (offline / "model.int8.onnx").write_bytes(b"int8")

    files = local_sherpa._model_files(offline, prefer_int8=True)
    assert files["model"].name == "model.int8.onnx"
    assert files["tokens"].name == "tokens.txt"
    assert local_sherpa._model_files(offline, prefer_int8=False)["model"].name == "model.onnx"

    streaming = tmp_path / "streaming"
    streaming.mkdir()
    (streaming / "tokens.txt").write_text("<blk> 0\n", encoding="utf-8")
    for name in (
        "encoder-epoch-99-avg-1.onnx",
        "encoder-epoch-99-avg-1.int8.onnx",
        "decoder-epoch-99-avg-1.onnx",
        "joiner-epoch-99-avg-1.onnx",
    ):
        (streaming / name).write_bytes(b"x")

    parts = local_sherpa._model_files(streaming, prefer_int8=True)
    assert "model" not in parts
    assert parts["encoder"].name == "encoder-epoch-99-avg-1.int8.onnx"
    assert parts["decoder"].name == "decoder-epoch-99-avg-1.onnx"
    assert parts["joiner"].name == "joiner-epoch-99-avg-1.onnx"


def test_filter_kwargs_matches_factory_signature():
    def factory(model: str, tokens: str, use_itn: bool = False) -> None:
        pass

    filtered = local_sherpa._filter_kwargs(
        factory, {"model": "m", "tokens": "t", "use_itn": True, "language": "zh", "debug": False}
    )
    assert filtered == {"model": "m", "tokens": "t", "use_itn": True}

    def tolerant(**kwargs) -> None:
        pass

    assert local_sherpa._filter_kwargs(tolerant, {"anything": 1}) == {"anything": 1}
