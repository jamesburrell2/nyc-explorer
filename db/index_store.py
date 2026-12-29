"""The explorer's index: exact balances, OP_RETURN data and recent block history.

Plain sqlite3, one transaction per block, so the index is always at exactly one
block. Every block's changes are kept for UNDO_DEPTH blocks to follow reorgs.
"""
import sqlite3
from collections import defaultdict

from db.chain import (WITNESS_COMMITMENT, Block, data_text, difficulty, is_unspendable,
                      op_return_data, script_address)

UNDO_DEPTH = 2880        # one day of 30-second blocks
BLOCK_TIME = 30          # seconds (target)

SCHEMA = """
CREATE TABLE IF NOT EXISTS indexer_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS balances (
    address TEXT PRIMARY KEY,
    balance_sat INTEGER NOT NULL,
    coins INTEGER NOT NULL,
    last_height INTEGER NOT NULL
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_balances_rank ON balances(balance_sat DESC);
CREATE TABLE IF NOT EXISTS block_undo (
    height INTEGER PRIMARY KEY, hash TEXT NOT NULL, prev_hash TEXT NOT NULL,
    supply_change TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS balance_undo (
    height INTEGER NOT NULL, address TEXT NOT NULL,
    change_sat INTEGER NOT NULL, change_coins INTEGER NOT NULL,
    PRIMARY KEY (height, address)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS difficulty_history (
    height INTEGER PRIMARY KEY, time INTEGER NOT NULL,
    difficulty REAL NOT NULL, hashrate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS op_returns (
    id INTEGER PRIMARY KEY,
    height INTEGER NOT NULL, time INTEGER NOT NULL,
    txid TEXT NOT NULL, vout INTEGER NOT NULL,
    data BLOB NOT NULL, text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_op_returns_height ON op_returns(height);
CREATE VIRTUAL TABLE IF NOT EXISTS op_return_search USING fts5(text, hex, tokenize='trigram');
"""


class ReorgError(Exception):
    """The block does not extend the index's current tip."""


def connect(path: str) -> sqlite3.Connection:
    # Autocommit mode: transactions are opened explicitly below.
    db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.executescript(SCHEMA)
    return db


def get_state(db, key: str, default: str = "") -> str:
    row = db.execute("SELECT value FROM indexer_state WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def _set_state(db, **values) -> None:
    db.executemany("INSERT OR REPLACE INTO indexer_state VALUES (?,?)",
                   [(k, str(v)) for k, v in values.items()])


def tip(db) -> tuple[int, str]:
    return int(get_state(db, "indexed_height", "-1")), get_state(db, "indexed_hash")


def add_op_return(db, height, time, txid, vout, data: bytes) -> None:
    text = data_text(data)
    row = db.execute("INSERT INTO op_returns(height,time,txid,vout,data,text) VALUES (?,?,?,?,?,?)",
                     (height, time, txid, vout, data, text)).lastrowid
    db.execute("INSERT INTO op_return_search(rowid,text,hex) VALUES (?,?,?)", (row, text, data.hex()))


def _change_balances(db, changes, height) -> None:
    db.executemany(
        """INSERT INTO balances VALUES (?,?,?,?) ON CONFLICT(address) DO UPDATE SET
           balance_sat = balance_sat + excluded.balance_sat,
           coins = coins + excluded.coins, last_height = excluded.last_height""",
        [(a, sat, coins, height) for a, (sat, coins) in changes.items()])
    db.executemany("DELETE FROM balances WHERE address=? AND coins=0", [(a,) for a in changes])


def block_inputs(block: Block) -> set[str]:
    """Transactions from earlier blocks whose outputs this block spends."""
    own = {tx.txid for tx in block.txs}
    return {txid for tx in block.txs for txid, _ in tx.inputs if txid not in own}


def apply_block(db, height: int, block: Block, previous: dict) -> None:
    """Add the next block. `previous` maps txid to outputs for block_inputs(block)."""
    old_height, old_hash = tip(db)
    if height != old_height + 1 or block.prev_hash != old_hash:
        raise ReorgError(f"block {height} does not follow the index tip {old_height}")
    changes = defaultdict(lambda: [0, 0])
    supply = 0
    outputs = {**previous, **{tx.txid: tx.outputs for tx in block.txs}}
    for tx in block.txs:
        moves = [(outputs[txid][n], -1) for txid, n in tx.inputs]
        moves += [(out, 1) for out in tx.outputs if not is_unspendable(out.script)]
        for out, sign in moves:
            supply += sign * out.value
            address = script_address(out.script)
            if address:
                changes[address][0] += sign * out.value
                changes[address][1] += sign
    db.execute("BEGIN IMMEDIATE")
    try:
        _change_balances(db, changes, height)
        db.executemany("INSERT INTO balance_undo VALUES (?,?,?,?)",
                       [(height, a, sat, coins) for a, (sat, coins) in changes.items()])
        db.execute("INSERT INTO block_undo VALUES (?,?,?,?)", (height, block.hash, block.prev_hash, str(supply)))
        for position, tx in enumerate(block.txs):
            for n, out in enumerate(tx.outputs):
                data = op_return_data(out.script)
                if data and not (position == 0 and data.startswith(WITNESS_COMMITMENT)):
                    add_op_return(db, height, block.time, tx.txid, n, data)
        add_history(db, height, block.time, block.bits)
        _set_state(db, indexed_height=height, indexed_hash=block.hash,
                   supply_sat=int(get_state(db, "supply_sat", "0")) + supply)
        for table in ("block_undo", "balance_undo"):
            db.execute(f"DELETE FROM {table} WHERE height<=?", (height - UNDO_DEPTH,))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


def add_history(db, height, time, bits) -> None:
    value = difficulty(bits)
    db.execute("INSERT OR REPLACE INTO difficulty_history VALUES (?,?,?,?)",
               (height, time, value, value * 2 ** 32 / BLOCK_TIME))


def undo_block(db) -> int:
    """Remove the newest block and return the new height."""
    height, _ = tip(db)
    row = db.execute("SELECT prev_hash, supply_change FROM block_undo WHERE height=?", (height,)).fetchone()
    if row is None:
        raise RuntimeError(f"cannot undo block {height}: rebuild with tools/build_index.py")
    changes = {a: (-sat, -coins) for a, sat, coins in db.execute(
        "SELECT address, change_sat, change_coins FROM balance_undo WHERE height=?", (height,))}
    db.execute("BEGIN IMMEDIATE")
    try:
        _change_balances(db, changes, height - 1)
        db.execute("DELETE FROM op_return_search WHERE rowid IN (SELECT id FROM op_returns WHERE height=?)", (height,))
        for table in ("op_returns", "block_undo", "balance_undo", "difficulty_history"):
            db.execute(f"DELETE FROM {table} WHERE height=?", (height,))
        _set_state(db, indexed_height=height - 1, indexed_hash=row[0],
                   supply_sat=int(get_state(db, "supply_sat", "0")) - int(row[1]))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return height - 1


# ── OP_RETURN search ─────────────────────────────────────────────────────────

MIN_QUERY = 3
MAX_QUERY = 200


def _aligned(hex_data: str, query: str) -> bool:
    """True if the query matches at a byte boundary, not halfway through a byte."""
    at = hex_data.find(query)
    while at >= 0 and at % 2:
        at = hex_data.find(query, at + 1)
    return at >= 0


def search_op_returns(db, query: str = "", limit: int = 25, offset: int = 0) -> list[dict]:
    """Newest first. Text matches ignore case; hex matches whole bytes."""
    db.create_function("aligned", 2, _aligned, deterministic=True)
    fields = "SELECT o.height, o.time, o.txid, o.vout, o.data, o.text FROM op_returns o"
    if not query:
        rows = db.execute(f"{fields} ORDER BY o.id DESC LIMIT ? OFFSET ?", (limit, offset))
    else:
        # The bytes to look for: the query as text, for messages inside binary
        # data, and as hex if it is hex. Three bytes would match by chance.
        raw = query.lower().removeprefix("0x")
        wanted = [query.encode("utf-8", "replace").hex()]
        if len(raw) % 2 == 0 and all(c in "0123456789abcdef" for c in raw):
            wanted.append(raw)
        wanted = [w for w in wanted if len(w) >= 8 or w == raw]
        phrase = '"' + query.replace('"', '""') + '"'
        rows = db.execute(
            f"""{fields} WHERE o.id IN (
                    SELECT rowid FROM op_return_search WHERE op_return_search MATCH ?
                    {"".join(""" UNION SELECT rowid FROM op_return_search
                        WHERE op_return_search MATCH ? AND aligned(hex, ?)""" for _ in wanted)})
                ORDER BY o.id DESC LIMIT ? OFFSET ?""",
            [f"text : {phrase}", *(v for w in wanted for v in (f'hex : "{w}"', w)), limit, offset])
    return [{"height": h, "time": t, "txid": x, "vout": n, "hex": d.hex(), "text": s, "size": len(d)}
            for h, t, x, n, d, s in rows]
