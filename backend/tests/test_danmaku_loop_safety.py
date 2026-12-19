from __future__ import annotations

import asyncio
import threading
import zlib

from app.bili import danmaku as danmaku_service

XML = (
    b'<?xml version="1.0" encoding="UTF-8"?><i><d p="1.00,1,25,16777215,1600000000,0,abc,1">'
    b"\xe4\xbd\xa0\xe5\xa5\xbd</d></i>"
)


class _SlowClient:
    def __init__(self, delay: float = 0.15) -> None:
        self.calls = 0
        self.delay = delay

    async def fetch_bytes(self, _url: str) -> bytes:
        self.calls += 1
        await asyncio.sleep(self.delay)
        return zlib.compress(XML)


def _spawn(coro_factory, results: list, errors: list) -> threading.Thread:
    def target() -> None:
        try:
            results.append(asyncio.run(coro_factory()))
        except BaseException as exc:
            errors.append(exc)

    return threading.Thread(target=target, daemon=True)


def test_danmaku_lock_survives_concurrent_event_loops():
    danmaku_service._cache.clear()
    client = _SlowClient()
    results: list = []
    errors: list = []
    threads = [_spawn(lambda: danmaku_service.get_danmaku(client, 888_000_001), results, errors) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors, f"跨事件循环用锁报错了: {errors[0]!r}"
    assert len(results) == 4
    assert all(result and result[0]["text"] == "你好" for result in results)


def test_loop_lock_gives_each_loop_its_own_instance():

    from app.concurrency import loop_lock

    holder = loop_lock()
    seen: list[object] = []

    async def grab() -> None:
        first = holder.get()
        second = holder.get()
        assert first is second
        seen.append(first)

    asyncio.run(grab())
    asyncio.run(grab())
    assert seen[0] is not seen[1]
