from __future__ import annotations

import asyncio

import httpx


async def test_local_models_endpoint_lists_catalog(api: httpx.AsyncClient):
    res = await api.get("/api/asr/local-models")
    assert res.status_code == 200
    data = res.json()
    ids = [item["id"] for item in data["items"]]
    assert "sensevoice" in ids and "paraformer" in ids
    assert all({"installed", "sizeMb", "label"} <= set(item) for item in data["items"])
    assert data["dir"] == "data/models/asr"
    assert "/" not in data["dir"] or data["dir"] == "data/models/asr"
    assert all(not str(item.get("path", "")).startswith(("/", "\\")) for item in data["items"])


async def test_local_model_download_rejects_unknown(api: httpx.AsyncClient):
    res = await api.post("/api/asr/local-models/download", json={"model": "whisper-large"})
    assert res.status_code == 400
    assert "未知的本地模型" in res.text


async def test_local_model_download_returns_job(api: httpx.AsyncClient, monkeypatch):
    from app.asr import models as asr_models

    called: dict[str, str] = {}

    def fake_ensure(model_id, progress=None, data_dir=None):
        called["model"] = model_id
        if progress:
            progress(0.5, "下载中")
        return "data/models/asr/paraformer"

    monkeypatch.setattr(asr_models, "ensure_model", fake_ensure)
    res = await api.post("/api/asr/local-models/download", json={"model": "paraformer"})
    assert res.status_code == 200
    job = res.json()
    assert job["kind"] == "asr-model"
    info = {}
    for _ in range(60):
        info = (await api.get(f"/api/asr/local-models/jobs/{job['id']}")).json()
        if info.get("status") in ("done", "error"):
            break
        await asyncio.sleep(0.05)
    assert info.get("status") == "done"
    assert called["model"] == "paraformer"
    assert info["result"]["path"] == "data/models/asr/paraformer"
    assert not info["result"]["path"].startswith(("/", "\\"))


async def test_local_model_job_missing_returns_404(api: httpx.AsyncClient):
    res = await api.get("/api/asr/local-models/jobs/deadbeef")
    assert res.status_code == 404
