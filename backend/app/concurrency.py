from __future__ import annotations

import asyncio
import weakref
from collections.abc import Callable
from typing import Any


class LoopScoped:
    __slots__ = ("_factory", "_items")

    def __init__(self, factory: Callable[[], Any]) -> None:
        self._factory = factory
        self._items: weakref.WeakKeyDictionary[Any, Any] = weakref.WeakKeyDictionary()

    def get(self) -> Any:
        loop = asyncio.get_running_loop()
        item = self._items.get(loop)
        if item is None:
            item = self._factory()
            self._items[loop] = item
        return item


def loop_lock() -> LoopScoped:
    return LoopScoped(asyncio.Lock)


def loop_semaphore(value: int) -> LoopScoped:
    return LoopScoped(lambda: asyncio.Semaphore(value))
