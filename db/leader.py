"""Elect one uvicorn worker to run the background tasks.

Two workers indexing at once is what corrupted the first rich list, so the lock
covers the indexer as well as the crawler. The lock is released by the kernel if
the holder dies, and another worker then takes over.
"""
import asyncio
import fcntl
import os

from config import settings


async def wait_for_leadership():
    """Return the open lock file once this process holds the lock. Keep it open."""
    path = os.path.join(os.path.dirname(os.path.abspath(settings.DB_PATH)), "background.lock")
    handle = open(path, "w")
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            await asyncio.sleep(15)
