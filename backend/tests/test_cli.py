from __future__ import annotations

import argparse

from app import cli


def test_client_reads_app_token_from_data_dir(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "app.token").write_text("file-token\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BILIDOCK_DATA_DIR", str(data))
    monkeypatch.delenv("BILIDOCK_APP_TOKEN", raising=False)
    args = argparse.Namespace(api="http://127.0.0.1:8080", token="")

    with cli._client(args) as client:
        assert client.headers["X-BiliDock-App-Token"] == "file-token"


def test_client_prefers_explicit_token(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BILIDOCK_APP_TOKEN", "env-token")
    args = argparse.Namespace(api="http://127.0.0.1:8080", token="explicit-token")

    with cli._client(args) as client:
        assert client.headers["X-BiliDock-App-Token"] == "explicit-token"
