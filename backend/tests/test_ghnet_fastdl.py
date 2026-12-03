from __future__ import annotations

import hashlib
import socket
from pathlib import Path

import httpx
import pytest

from app.asr import fastdl, ghnet, models


def test_resolve_host_ips_merges_sources_and_filters_ipv4(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(ghnet, "_system_ips", lambda host: ["1.1.1.1", "1.1.1.1"])
    monkeypatch.setattr(ghnet, "_query_plain_dns", lambda host, server, timeout=0: ["2.2.2.2"])
    monkeypatch.setattr(ghnet, "_query_doh", lambda host, endpoint, timeout=0: ["3.3.3.3"])
    monkeypatch.setattr(ghnet, "_query_dot", lambda host, server, sni, timeout=0: ["4.4.4.4"])

    ips = ghnet.resolve_host_ips("github.com")

    assert ips == ["1.1.1.1", "2.2.2.2", "3.3.3.3", "4.4.4.4"]


def test_resolve_host_ips_returns_empty_when_all_sources_fail(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(ghnet, "_system_ips", lambda host: [])
    monkeypatch.setattr(ghnet, "_query_plain_dns", lambda host, server, timeout=0: [])
    monkeypatch.setattr(ghnet, "_query_doh", lambda host, endpoint, timeout=0: [])
    monkeypatch.setattr(ghnet, "_query_dot", lambda host, server, sni, timeout=0: [])

    assert ghnet.resolve_host_ips("github.com") == []


def test_resolve_host_ips_rejects_ipv6(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(ghnet, "_system_ips", lambda host: ["2606:50c0:8000::154"])
    monkeypatch.setattr(ghnet, "_query_plain_dns", lambda host, server, timeout=0: [])
    monkeypatch.setattr(ghnet, "_query_doh", lambda host, endpoint, timeout=0: [])
    monkeypatch.setattr(ghnet, "_query_dot", lambda host, server, sni, timeout=0: [])

    assert ghnet.resolve_host_ips("github.com") == []


def test_is_github_like_covers_release_cdn_and_jsdelivr():
    assert ghnet.is_github_like("github.com")
    assert ghnet.is_github_like("release-assets.githubusercontent.com")
    assert ghnet.is_github_like("cdn.jsdelivr.net")
    assert ghnet.is_github_like("fastly.jsdelivr.net")
    assert not ghnet.is_github_like("example.com")


def test_verify_ip_reports_failure_for_bad_host(monkeypatch: pytest.MonkeyPatch):
    def boom(*args, **kwargs):
        raise OSError("unreachable")

    monkeypatch.setattr(socket, "create_connection", boom)
    ok, _rtt = ghnet.verify_ip("1.2.3.4", "github.com")
    assert ok is False


def test_direct_targets_replace_host_with_ip(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(ghnet, "resolve_host_ips", lambda host, **kwargs: ["5.6.7.8"])

    targets = ghnet.direct_targets("https://github.com/a/b")

    assert targets == [("https://5.6.7.8/a/b", "github.com")]


def test_direct_targets_ignores_non_https(monkeypatch: pytest.MonkeyPatch):
    assert ghnet.direct_targets("http://github.com/a") == []


def test_github_ip_transport_rewrites_url_and_keeps_sni(monkeypatch: pytest.MonkeyPatch):
    captured: list[httpx.Request] = []

    transport = ghnet.GitHubIPTransport(hosts=("github.com",))
    monkeypatch.setattr(ghnet, "resolve_host_ips", lambda host, **kwargs: ["9.9.9.9"])

    def fake_handle(self, request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake_handle)

    request = httpx.Request("GET", "https://github.com/k2-fsa/x")
    transport.handle_request(request)

    assert captured[0].url.host == "9.9.9.9"
    assert captured[0].headers["Host"] == "github.com"
    assert captured[0].extensions["sni_hostname"] == "github.com"


def test_github_ip_transport_skips_non_github_hosts(monkeypatch: pytest.MonkeyPatch):
    captured: list[httpx.Request] = []

    transport = ghnet.GitHubIPTransport(hosts=("github.com",))
    monkeypatch.setattr(ghnet, "resolve_host_ips", lambda host, **kwargs: ["9.9.9.9"])

    def fake_handle(self, request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake_handle)

    request = httpx.Request("GET", "https://example.com/x")
    transport.handle_request(request)

    assert captured[0].url.host == "example.com"
    assert "sni_hostname" not in captured[0].extensions


class _FakeStream:
    def __init__(self, payload: bytes, status: int = 200, headers: dict | None = None):
        self._payload = payload
        self.status_code = status
        self.headers = headers or {}

    def iter_bytes(self, size: int = 0):
        for start in range(0, len(self._payload), max(size or 1, 1)):
            yield self._payload[start : start + max(size or 1, 1)]

    def close(self) -> None:
        return None


def _patch_client(monkeypatch: pytest.MonkeyPatch, handler) -> None:

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def build_request(self, method, url, headers=None, **kwargs):
            return httpx.Request(method, url, headers=headers or {})

        def send(self, request, stream=False):
            return handler(request)

    class _ResponseCtx:
        def __init__(self, response):
            self._response = response

        def __enter__(self):
            return self._response

        def __exit__(self, *exc):
            return False

        def __getattr__(self, name):
            return getattr(self._response, name)

    def factory(*args, **kwargs):
        client = _FakeClient()
        original_send = client.send

        def send(request, stream=False):
            return _ResponseCtx(original_send(request, stream=stream))

        client.send = send
        return client

    monkeypatch.setattr(fastdl, "_client", factory)


def _range_handler(payload: bytes, seen: list[str], fail_first: bool = False):

    class _Resp:
        status_code = 206
        headers: dict = {}

        def iter_bytes(self, size=0):
            yield self._body

        def close(self):
            return None

    state = {"n": 0}

    def handler(request: httpx.Request):
        state["n"] += 1
        if fail_first and state["n"] == 1:
            raise httpx.ConnectError("reset", request=request)
        rng = request.headers.get("Range", "")
        seen.append(rng)
        body = payload
        if rng.startswith("bytes="):
            spec = rng.split("=", 1)[1]
            start_text, _, end_text = spec.partition("-")
            start = int(start_text or 0)
            end = int(end_text) if end_text else len(payload) - 1
            body = payload[start : end + 1]
        resp = _Resp()
        resp._body = body
        resp.headers = {
            "content-length": str(len(body)),
            "content-range": f"bytes {rng.split('=', 1)[1] if rng else '0-'}/{len(payload)}",
        }
        return resp

    return handler


def test_probe_channel_measures_real_speed_with_mock_transport(monkeypatch: pytest.MonkeyPatch):

    payload = b"x" * (128 * 1024)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload)

    def factory(*args, **kwargs):
        return httpx.Client(transport=httpx.MockTransport(handler), timeout=5.0)

    monkeypatch.setattr(fastdl, "_client", factory)

    channel = fastdl.Channel(name="mock", url="https://github.com/a")
    speed = fastdl.probe_channel(channel)

    assert speed > 0


def test_probe_channel_returns_zero_on_error(monkeypatch: pytest.MonkeyPatch):
    def boom(*args, **kwargs):
        raise httpx.ConnectError("reset")

    monkeypatch.setattr(fastdl, "_client", boom)

    channel = fastdl.Channel(name="x", url="https://github.com/a")
    assert fastdl.probe_channel(channel) == 0.0


def test_rank_channels_sorts_by_speed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(fastdl, "probe_channel", lambda ch, timeout=0: {"slow": 1.0, "fast": 100.0}[ch.name])

    channels = [fastdl.Channel(name="slow", url="https://a/"), fastdl.Channel(name="fast", url="https://b/")]
    ranked = fastdl.rank_channels(channels)

    assert [item[0].name for item in ranked] == ["fast", "slow"]


def test_channels_for_includes_mirrors_direct_and_ip_variants(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(ghnet, "resolve_host_ips", lambda host, **kwargs: ["1.1.1.1"])

    channels = fastdl.channels_for("https://github.com/a", ("https://mirror.example/",))
    names = [ch.name for ch in channels]

    assert names[0] == "镜像 https://mirror.example"
    assert "直连" in names
    ip_channel = next(ch for ch in channels if "直连+IP" in ch.name)
    assert ip_channel.direct is True
    assert ip_channel.host == "github.com"
    assert ip_channel.ip == "1.1.1.1"


def test_content_length_closes_response(monkeypatch: pytest.MonkeyPatch):
    closed = []

    class Response:
        status_code = 206
        headers = {"content-range": "bytes 0-0/123"}

        def close(self):
            closed.append(True)

    class Client:
        def build_request(self, method, url, headers=None):
            return httpx.Request(method, url, headers=headers or {})

        def send(self, request):
            return Response()

    assert fastdl._content_length(Client(), fastdl.Channel("x", "https://x.example/a")) == 123
    assert closed == [True]


def test_resumed_segment_rejects_full_200_response(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    payload = b"0123456789" * 10
    dest = tmp_path / "model.bin"
    parts = dest.with_name(dest.name + ".parts")
    parts.mkdir()
    (parts / "part-000").write_bytes(payload[:10])

    class Response:
        status_code = 200
        headers = {"content-length": str(len(payload))}

        def iter_bytes(self, size=0):
            yield payload

        def close(self):
            return None

    def handler(request):
        return Response()

    monkeypatch.setattr(fastdl, "channels_for", lambda url, prefixes=(): [fastdl.Channel("only", url)])
    monkeypatch.setattr(fastdl, "rank_channels", lambda channels, timeout=0: [(channels[0], 1.0)])
    _patch_client(monkeypatch, handler)

    with pytest.raises(RuntimeError, match="206"):
        fastdl.download_parallel("https://github.com/x", dest, threads=1, lanes=1, retries=1)
    assert not dest.exists()


def test_download_parallel_falls_back_to_next_channel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    payload = b"model-bytes" * 100
    tried: list[str] = []

    class _Resp:
        status_code = 200
        headers = {"content-length": str(len(payload))}

        def iter_bytes(self, size=0):
            yield payload

        def close(self):
            return None

    def handler(request: httpx.Request):
        tried.append(str(request.url))
        if len(tried) == 1:
            raise httpx.ConnectError("reset", request=request)
        return _Resp()

    monkeypatch.setattr(fastdl, "channels_for", lambda url, prefixes=(): [fastdl.Channel(name="only", url=url)])

    monkeypatch.setattr(fastdl, "rank_channels", lambda channels, timeout=0: [(ch, 1.0) for ch in channels])
    _patch_client(monkeypatch, handler)

    dest = tmp_path / "model.bin"
    report = fastdl.download_parallel("https://github.com/a", dest, threads=2)

    assert dest.read_bytes() == payload
    assert len(tried) >= 2
    assert report.channel


def test_download_parallel_resumes_from_partial_segments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):

    payload = b"0123456789" * 100
    dest = tmp_path / "model.bin"
    parts = dest.with_name(dest.name + ".parts")
    parts.mkdir(parents=True)

    (parts / "part-000").write_bytes(payload[:100])

    seen_ranges: list[str] = []

    handler = _range_handler(payload, seen_ranges)
    monkeypatch.setattr(fastdl, "channels_for", lambda url, prefixes=(): [fastdl.Channel(name="only", url=url)])
    monkeypatch.setattr(fastdl, "rank_channels", lambda channels, timeout=0: [(ch, 1.0) for ch in channels])
    _patch_client(monkeypatch, handler)

    fastdl.download_parallel("https://github.com/a", dest, threads=2)

    assert any("bytes=100-" in item for item in seen_ranges)


def test_cleanup_parts_removes_partial_files(tmp_path: Path):
    dest = tmp_path / "model.bin"
    parts = dest.with_name(dest.name + ".parts")
    parts.mkdir()
    (parts / "part-000").write_bytes(b"x")

    fastdl.cleanup_parts(dest)

    assert not parts.exists()


def test_download_fast_falls_back_to_plain_download(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):

    calls: list[str] = []

    def boom(*args, **kwargs):
        raise RuntimeError("no channel works")

    monkeypatch.setattr(fastdl, "download_parallel", boom)

    def fake_download(url, dest, **kwargs):
        calls.append(url)
        assert kwargs["expected_sha256"] == "ab" * 32
        Path(dest).write_bytes(b"ok")
        return Path(dest)

    monkeypatch.setattr(models, "download", fake_download)

    dest = tmp_path / "model.bin"
    assert models.download_fast("https://github.com/a", dest, expected_sha256="ab" * 32) == dest
    assert calls


def test_download_fast_skips_existing_file(tmp_path: Path):
    dest = tmp_path / "model.bin"
    dest.write_bytes(b"already")
    assert models.download_fast("https://github.com/a", dest) == dest
    assert dest.read_bytes() == b"already"


def test_gh_mirrors_are_https_and_unique():
    assert models.GH_MIRRORS
    assert all(item.startswith("https://") for item in models.GH_MIRRORS)
    assert len(set(models.GH_MIRRORS)) == len(models.GH_MIRRORS)


def test_fallback_local_model_ids_match_the_real_catalog():

    from app.asr import engines

    fallback = {item["id"] for item in engines._FALLBACK_LOCAL}
    real = {item.id for item in models.CATALOG}

    assert fallback == real


def test_engine_catalog_local_models_match_catalog():

    from app.asr import engines

    listed = {item["id"] for item in engines.models_for("local")}

    assert listed == {item.id for item in models.CATALOG}


def test_download_parallel_uses_multiple_channels_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    payload = b"0123456789" * 100
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request):
        seen.append((request.headers.get("Host", ""), request.headers.get("Range", "")))
        return _range_handler(payload, [])(request)

    channels = [
        fastdl.Channel(name="a", url="https://a.example/x"),
        fastdl.Channel(name="b", url="https://b.example/x"),
    ]
    monkeypatch.setattr(fastdl, "channels_for", lambda url, prefixes=(): channels)
    monkeypatch.setattr(fastdl, "rank_channels", lambda chans, timeout=0: [(ch, 100.0) for ch in chans])
    _patch_client(monkeypatch, handler)

    dest = tmp_path / "model.bin"
    report = fastdl.download_parallel("https://github.com/x", dest, threads=2, lanes=2)

    assert dest.read_bytes() == payload
    assert report.lanes == 2
    hosts = {host for host, _ in seen}
    assert len(hosts) == 2


def test_download_parallel_rejects_wrong_sha256(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    payload = b"hello" * 100
    monkeypatch.setattr(fastdl, "channels_for", lambda url, prefixes=(): [fastdl.Channel(name="a", url="https://a/x")])
    monkeypatch.setattr(fastdl, "rank_channels", lambda chans, timeout=0: [(ch, 100.0) for ch in chans])
    _patch_client(monkeypatch, _range_handler(payload, []))

    dest = tmp_path / "model.bin"
    with pytest.raises(RuntimeError, match="sha256"):
        fastdl.download_parallel("https://github.com/x", dest, expected_sha256="00" * 32)


def test_download_parallel_accepts_matching_sha256(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    payload = b"hello" * 100
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(fastdl, "channels_for", lambda url, prefixes=(): [fastdl.Channel(name="a", url="https://a/x")])
    monkeypatch.setattr(fastdl, "rank_channels", lambda chans, timeout=0: [(ch, 100.0) for ch in chans])
    _patch_client(monkeypatch, _range_handler(payload, []))

    dest = tmp_path / "model.bin"
    report = fastdl.download_parallel("https://github.com/x", dest, expected_sha256=digest)
    assert report.sha256 == digest


def test_download_parallel_rejects_unexpected_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    payload = b"hello" * 100
    monkeypatch.setattr(fastdl, "channels_for", lambda url, prefixes=(): [fastdl.Channel(name="a", url="https://a/x")])
    monkeypatch.setattr(fastdl, "rank_channels", lambda chans, timeout=0: [(ch, 100.0) for ch in chans])
    _patch_client(monkeypatch, _range_handler(payload, []))

    dest = tmp_path / "model.bin"
    with pytest.raises(RuntimeError, match="大小"):
        fastdl.download_parallel("https://github.com/x", dest, expected_size=len(payload) + 1)


def test_sha256_of_matches_hashlib(tmp_path: Path):
    payload = b"abc" * 1000
    path = tmp_path / "x.bin"
    path.write_bytes(payload)
    assert fastdl.sha256_of(path) == hashlib.sha256(payload).hexdigest()


def test_env_lanes_and_threads_are_bounded(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("BILIDOCK_MODEL_LANES", "99")
    monkeypatch.setenv("BILIDOCK_MODEL_THREADS", "0")
    assert fastdl.env_lanes() <= 6
    assert fastdl.env_threads() >= 1
