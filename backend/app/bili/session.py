from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from ..config import Settings
from ..store import Store
from .client import BiliClient


@asynccontextmanager
async def bili_session(settings: Settings, store: Store) -> AsyncIterator[BiliClient]:

    client = BiliClient(settings, store)
    try:
        await client.init()
        yield client
    finally:
        await client.close()
