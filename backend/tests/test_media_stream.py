from __future__ import annotations

import re

import httpx

from app import media
from app.media_token import proxied


class _TruncatedResponse:
    status_code = 206
    url = "https://media.example/video.mp4"

    def __init__(self, body: bytes, start: int, end: int, total: int, *, truncate: bool):
        self.headers = httpx.Headers(
            {
                "content-type": "video/mp4",
                "content-length": str(end - start + 1),
                "content-range": f"bytes {start}-{end}/{total}",
                "accept-ranges": "bytes",
            }
        )
        self.body = body
        self.truncate = truncate

    def aiter_raw(self, _chunk_size=None):
        async def iterator():
            yield self.body
            if self.truncate:
                raise httpx.RemoteProtocolError("upstream cut the response")

        return iterator()

    async def aclose(self):
        return None


async def test_media_proxy_resumes_a_truncated_upstream(api, app, monkeypatch):
    payload = b"abcdefgh"
    requested: list[str | None] = []

    async def fake_open(_client, _url, *, range_header=None, **_kwargs):
        requested.append(range_header)
        match = re.fullmatch(r"bytes=(\d+)-(\d+)", str(range_header))
        assert match
        start, end = (int(value) for value in match.groups())
        assert end == len(payload) - 1
        return _TruncatedResponse(
            payload[start : min(end + 1, start + 4)],
            start,
            end,
            len(payload),
            truncate=start == 0,
        )

    monkeypatch.setattr(media, "_open_media", fake_open)
    path = proxied("https://media.example/video.mp4", app.state.settings.secret_key, endpoint="/media/bili")
    response = await api.get(path, headers={"Range": "bytes=0-7"})

    assert response.status_code == 206
    assert response.content == payload
    assert requested == ["bytes=0-7", "bytes=4-7"]
