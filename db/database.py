"""The read connection shared by the pages. The background tasks have their own."""
import os

import aiosqlite

from config import settings
from db import crawler, index_store

_db: aiosqlite.Connection | None = None


async def get_db() -> aiosqlite.Connection:
    global _db
    if _db is None:
        _db = await aiosqlite.connect(f"file:{settings.DB_PATH}?mode=ro", uri=True, timeout=10)
        _db.row_factory = aiosqlite.Row
        await _db.execute("PRAGMA cache_size=-32000")  # 32 MB
    return _db


async def close_db() -> None:
    global _db
    if _db:
        await _db.close()
        _db = None


def init_schema() -> None:
    os.makedirs(os.path.dirname(os.path.abspath(settings.DB_PATH)), exist_ok=True)
    index_store.connect(settings.DB_PATH).close()
    crawler.connect(settings.DB_PATH).close()
