from __future__ import annotations

import pytest

from app.bili import video as video_service

BV = "BV1xx411c7mD"


def _rep(qid, height, bandwidth, url):
    return {
        "id": qid,
        "width": int(height * 16 / 9),
        "height": height,
        "fps": 25,
        "bandwidth": bandwidth,
        "codecs": "avc1.64001f",
        "url": url,
        "initRange": "0-800",
        "indexRange": "801-2000",
    }


def fake_play():
    return {
        "dash": True,
        "duration": 120,
        "qualities": [
            _rep(80, 1080, 2600000, "https://cdn/1080.m4s"),
            _rep(64, 720, 1800000, "https://cdn/720.m4s"),
            _rep(32, 480, 790000, "https://cdn/480.m4s"),
        ],
        "audios": [
            {
                "id": 30280,
                "bandwidth": 320000,
                "codecs": "mp4a.40.2",
                "url": "https://cdn/audio.m4s",
                "initRange": "0-700",
                "indexRange": "701-1500",
            }
        ],
    }


@pytest.fixture()
def stub_playurl(monkeypatch):
    async def fake_get_playurl(*args, **kwargs):
        return fake_play()

    monkeypatch.setattr(video_service, "get_playurl", fake_get_playurl)


async def test_mpd_keeps_only_requested_quality(api, stub_playurl):
    response = await api.get(f"/api/video/{BV}/mpd", params={"cid": 1, "qn": 32})
    assert response.status_code == 200
    body = response.text
    assert body.count("<Representation ") == 2
    assert 'height="480"' in body
    assert 'height="1080"' not in body
    assert "480.m4s" in body


async def test_mpd_without_qn_keeps_all_representations(api, stub_playurl):
    response = await api.get(f"/api/video/{BV}/mpd", params={"cid": 1})
    assert response.status_code == 200
    body = response.text
    assert body.count("<Representation ") == 4


async def test_mpd_audio_track_selection(api, stub_playurl):
    response = await api.get(f"/api/video/{BV}/mpd", params={"cid": 1, "qn": 32, "audio": 30280})
    assert response.status_code == 200
    assert "audio.m4s" in response.text


async def test_mpd_unknown_qn_falls_back_to_best(api, stub_playurl):
    response = await api.get(f"/api/video/{BV}/mpd", params={"cid": 1, "qn": 999})
    assert response.status_code == 200
    assert 'height="1080"' in response.text


async def test_mpd_passes_bangumi_episode_id(api, monkeypatch):
    calls = []

    async def fake_get_playurl(*args, **kwargs):
        calls.append(kwargs)
        return fake_play()

    monkeypatch.setattr(video_service, "get_playurl", fake_get_playurl)
    response = await api.get(f"/api/video/{BV}/mpd", params={"cid": 1, "bangumi": "true", "ep_id": 267852})

    assert response.status_code == 200
    assert calls[0]["bangumi"] is True
    assert calls[0]["ep_id"] == 267852
