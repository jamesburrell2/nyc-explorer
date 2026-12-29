"""Follows the node's best chain and keeps the index at its tip."""
import asyncio
import logging

from clients import rpc
from config import settings
from db import index_store as store
from db.chain import parse_block, parse_tx
from db.database import get_db

logger = logging.getLogger("indexer")

POLL_SECONDS = 5
BATCH = 50


async def _fetch_outputs(txids) -> dict:
    txids = sorted(txids)
    found = {}
    for i in range(0, len(txids), BATCH):
        part = txids[i:i + BATCH]
        raws = await rpc.batch([("getrawtransaction", [t, False]) for t in part])
        found.update({t: parse_tx(bytes.fromhex(r))[0].outputs for t, r in zip(part, raws)})
    return found


async def catch_up(db) -> int:
    """Bring the index to the node's tip. Returns how many blocks were added."""
    added = 0
    height, tip_hash = store.tip(db)
    while height >= 0 and (height > await rpc.getblockcount() or await rpc.getblockhash(height) != tip_hash):
        logger.warning("Block %d is no longer in the main chain, undoing it", height)
        height = await asyncio.to_thread(store.undo_block, db)
        _, tip_hash = store.tip(db)
    target = await rpc.getblockcount()
    while height < target:
        block_hash = await rpc.getblockhash(height + 1)
        block = parse_block(bytes.fromhex(await rpc.call("getblock", block_hash, 0)))
        previous = await _fetch_outputs(store.block_inputs(block))
        await asyncio.to_thread(store.apply_block, db, height + 1, block, previous)
        height += 1
        added += 1
    return added


def retry_delay(failures: int) -> int:
    """Seconds to the next check. Kept short, as a node restart takes minutes."""
    return min(POLL_SECONDS * 2 ** min(failures, 10), 30)


async def run_indexer() -> None:
    db = await asyncio.to_thread(store.connect, settings.DB_PATH)
    failures = 0
    try:
        while True:
            try:
                added = await catch_up(db)
                if added:
                    logger.info("Indexed %d block(s), now at %d", added, store.tip(db)[0])
                failures = 0
            except store.ReorgError as exc:
                logger.info("%s, checking the chain again", exc)
            except Exception:
                failures += 1
                logger.exception("Indexer failed, trying again")
            await asyncio.sleep(retry_delay(failures))
    finally:
        db.close()


# ── Queries for the pages ────────────────────────────────────────────────────

async def _state(key: str, default: str) -> str:
    db = await get_db()
    async with db.execute("SELECT value FROM indexer_state WHERE key=?", (key,)) as cur:
        row = await cur.fetchone()
    return row["value"] if row else default


async def get_supply_sat() -> int:
    return int(await _state("supply_sat", "0"))


async def get_rich_list(limit: int = 100) -> list[dict]:
    db = await get_db()
    async with db.execute(
        """SELECT address, balance_sat, coins, last_height FROM balances
           ORDER BY balance_sat DESC LIMIT ?""", (max(1, min(limit, 500)),)) as cur:
        return [dict(r) for r in await cur.fetchall()]


async def get_indexed_balance(address: str) -> int | None:
    """Exact confirmed balance, or None while the index is behind the node."""
    if not (await get_indexer_status())["synced"]:
        return None
    db = await get_db()
    async with db.execute("SELECT balance_sat FROM balances WHERE address=?", (address,)) as cur:
        row = await cur.fetchone()
    return row["balance_sat"] if row else 0


async def search_op_returns(query: str, limit: int, offset: int) -> list[dict]:
    # A connection of its own: a slow search must not hold up the other pages.
    def run():
        import sqlite3
        db = sqlite3.connect(f"file:{settings.DB_PATH}?mode=ro", uri=True, timeout=5)
        try:
            return store.search_op_returns(db, query, limit, offset)
        finally:
            db.close()
    return await asyncio.to_thread(run)


async def get_indexer_status() -> dict:
    tip = await rpc.getblockcount()
    indexed = int(await _state("indexed_height", "-1"))
    return {
        "tip": tip,
        "indexed": indexed,
        "behind": max(0, tip - indexed),
        "progress_pct": round(min(100.0, (indexed + 1) / (tip + 1) * 100), 2),
        "synced": tip - indexed <= 3,
    }
