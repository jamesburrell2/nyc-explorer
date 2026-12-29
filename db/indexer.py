"""Background UTXO indexer.

Processes blocks sequentially from genesis, maintaining:
- address_balances: confirmed balance + tx count per address
- utxos: every unspent output
- block_cache: lightweight block summary for fast list rendering
- difficulty_history: for hashrate chart

The indexer runs as an asyncio background task. It yields control
frequently so it doesn't starve the web server.
"""
import asyncio
import logging
from typing import AsyncGenerator

from clients import rpc
from db.database import get_db

logger = logging.getLogger("indexer")

BATCH_SIZE = 50          # blocks per commit
YIELD_EVERY = 10         # yield to event loop every N blocks
NYC_BLOCK_TIME = 60      # seconds (target)


async def _get_state(key: str, default: str) -> str:
    db = await get_db()
    async with db.execute("SELECT value FROM indexer_state WHERE key=?", (key,)) as cur:
        row = await cur.fetchone()
    return row["value"] if row else default


async def _set_state(key: str, value: str) -> None:
    db = await get_db()
    await db.execute(
        "INSERT OR REPLACE INTO indexer_state(key, value) VALUES (?,?)",
        (key, value),
    )
    await db.commit()


async def get_indexed_height() -> int:
    return int(await _get_state("indexed_height", "-1"))


async def _process_block(block: dict) -> None:
    """Update UTXOs and address_balances from a single verbose block."""
    db = await get_db()
    height = block["height"]

    # Cache lightweight block summary
    await db.execute(
        """INSERT OR REPLACE INTO block_cache
           (height, hash, time, tx_count, size, difficulty, miner)
           VALUES (?,?,?,?,?,?,?)""",
        (
            height,
            block["hash"],
            block["time"],
            len(block["tx"]),
            block.get("size", 0),
            block.get("difficulty", 0),
            None,  # miner extraction skipped for perf
        ),
    )

    # Difficulty / hashrate history (every block)
    hashrate = block.get("difficulty", 0) * (2 ** 32) / NYC_BLOCK_TIME
    await db.execute(
        "INSERT OR REPLACE INTO difficulty_history(height,time,difficulty,hashrate) VALUES (?,?,?,?)",
        (height, block["time"], block.get("difficulty", 0), hashrate),
    )

    for tx in block["tx"]:
        txid = tx["txid"]

        # ── Inputs: mark UTXOs as spent, debit address balances ──────────
        for vin in tx.get("vin", []):
            if "coinbase" in vin:
                continue
            prev_txid = vin["txid"]
            prev_vout = vin["vout"]
            async with db.execute(
                "SELECT address, amount_sat FROM utxos WHERE txid=? AND vout=? AND spent=0",
                (prev_txid, prev_vout),
            ) as cur:
                row = await cur.fetchone()
            if row:
                await db.execute(
                    "UPDATE utxos SET spent=1 WHERE txid=? AND vout=?",
                    (prev_txid, prev_vout),
                )
                await db.execute(
                    """INSERT INTO address_balances(address, balance_sat, tx_count, last_seen)
                       VALUES (?,?,1,?)
                       ON CONFLICT(address) DO UPDATE SET
                           balance_sat = balance_sat - excluded.balance_sat,
                           tx_count    = tx_count + 1,
                           last_seen   = excluded.last_seen""",
                    (row["address"], row["amount_sat"], height),
                )

        # ── Outputs: insert UTXOs, credit address balances ────────────────
        for vout in tx.get("vout", []):
            spk = vout.get("scriptPubKey", {})
            addresses = spk.get("addresses", spk.get("address", None))
            if addresses is None:
                continue
            if isinstance(addresses, str):
                addresses = [addresses]
            if not addresses:
                continue
            address = addresses[0]
            amount_sat = int(round(vout["value"] * 1e8))
            n = vout["n"]

            await db.execute(
                """INSERT OR IGNORE INTO utxos(txid,vout,address,amount_sat,height,spent)
                   VALUES (?,?,?,?,?,0)""",
                (txid, n, address, amount_sat, height),
            )
            await db.execute(
                """INSERT INTO address_balances(address, balance_sat, tx_count, last_seen)
                   VALUES (?,?,1,?)
                   ON CONFLICT(address) DO UPDATE SET
                       balance_sat = balance_sat + excluded.balance_sat,
                       tx_count    = tx_count + 1,
                       last_seen   = excluded.last_seen""",
                (address, amount_sat, height),
            )


async def run_indexer() -> None:
    """Main indexer loop — runs indefinitely as a background task."""
    from db.database import init_schema
    await init_schema()

    while True:
        try:
            tip = await rpc.getblockcount()
            indexed = await get_indexed_height()

            if indexed >= tip:
                await asyncio.sleep(15)
                continue

            start = indexed + 1
            end = min(start + BATCH_SIZE - 1, tip)
            logger.info("Indexing blocks %d – %d (tip=%d)", start, end, tip)

            db = await get_db()
            for height in range(start, end + 1):
                block = await rpc.getblock(height, 2)  # verbosity=2 → full tx data
                await _process_block(block)

                if height % YIELD_EVERY == 0:
                    await db.commit()
                    await asyncio.sleep(0)  # yield to event loop

            await db.commit()
            await _set_state("indexed_height", str(end))

        except asyncio.CancelledError:
            logger.info("Indexer cancelled")
            return
        except Exception as exc:
            logger.exception("Indexer error: %s — retrying in 30s", exc)
            await asyncio.sleep(30)


async def get_rich_list(limit: int = 100) -> list[dict]:
    db = await get_db()
    async with db.execute(
        """SELECT address, balance_sat, tx_count, last_seen
           FROM address_balances
           WHERE balance_sat > 0
           ORDER BY balance_sat DESC
           LIMIT ?""",
        (limit,),
    ) as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def get_indexer_status() -> dict:
    tip = await rpc.getblockcount()
    indexed = await get_indexed_height()
    pct = round((indexed + 1) / (tip + 1) * 100, 2) if tip > 0 else 0
    return {
        "tip": tip,
        "indexed": indexed,
        "behind": tip - indexed,
        "progress_pct": pct,
        "synced": indexed >= tip,
    }
