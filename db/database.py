"""SQLite database setup using aiosqlite."""
import aiosqlite
from config import settings

_db: aiosqlite.Connection | None = None


async def get_db() -> aiosqlite.Connection:
    global _db
    if _db is None:
        import os
        os.makedirs(os.path.dirname(settings.DB_PATH), exist_ok=True)
        _db = await aiosqlite.connect(settings.DB_PATH)
        _db.row_factory = aiosqlite.Row
        await _db.execute("PRAGMA journal_mode=WAL")
        await _db.execute("PRAGMA synchronous=NORMAL")
        await _db.execute("PRAGMA cache_size=-32000")  # 32 MB
    return _db


async def close_db() -> None:
    global _db
    if _db:
        await _db.close()
        _db = None


async def init_schema() -> None:
    db = await get_db()
    await db.executescript("""
        CREATE TABLE IF NOT EXISTS indexer_state (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS address_balances (
            address     TEXT PRIMARY KEY,
            balance_sat INTEGER NOT NULL DEFAULT 0,
            tx_count    INTEGER NOT NULL DEFAULT 0,
            last_seen   INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS utxos (
            txid        TEXT NOT NULL,
            vout        INTEGER NOT NULL,
            address     TEXT NOT NULL,
            amount_sat  INTEGER NOT NULL,
            height      INTEGER NOT NULL,
            spent       INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (txid, vout)
        );
        CREATE INDEX IF NOT EXISTS idx_utxos_address ON utxos(address);
        CREATE INDEX IF NOT EXISTS idx_utxos_unspent ON utxos(address, spent);

        CREATE TABLE IF NOT EXISTS block_cache (
            height      INTEGER PRIMARY KEY,
            hash        TEXT NOT NULL,
            time        INTEGER NOT NULL,
            tx_count    INTEGER NOT NULL,
            size        INTEGER NOT NULL,
            difficulty  REAL NOT NULL,
            miner       TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_block_cache_hash ON block_cache(hash);

        CREATE TABLE IF NOT EXISTS crawled_nodes (
            ip          TEXT NOT NULL,
            port        INTEGER NOT NULL DEFAULT 17020,
            subversion  TEXT    NOT NULL DEFAULT '',
            protocol    INTEGER NOT NULL DEFAULT 0,
            height      INTEGER NOT NULL DEFAULT 0,
            services    INTEGER NOT NULL DEFAULT 0,
            last_seen   INTEGER NOT NULL DEFAULT 0,
            reachable   INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (ip, port)
        );
        CREATE INDEX IF NOT EXISTS idx_crawled_reachable ON crawled_nodes(reachable);

        CREATE TABLE IF NOT EXISTS difficulty_history (
            height      INTEGER PRIMARY KEY,
            time        INTEGER NOT NULL,
            difficulty  REAL NOT NULL,
            hashrate    REAL NOT NULL
        );
    """)
    await db.commit()
