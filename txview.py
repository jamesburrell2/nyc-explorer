"""Exact amounts for the pages, worked out from raw transactions."""
import asyncio

from clients import rpc
from db.chain import Tx, is_unspendable, parse_tx, script_address

BATCH = 50
MAX_PREVIOUS = 1000  # lookups per address page; the largest transactions show no amount


async def fetch_txs(txids) -> dict[str, Tx]:
    """Raw transactions by ID. Ones the node no longer knows are left out."""
    txids = list(dict.fromkeys(txids))
    parts = [txids[i:i + BATCH] for i in range(0, len(txids), BATCH)]

    async def fetch(part):
        raws = await rpc.batch([("getrawtransaction", [t, False]) for t in part], skip_errors=True)
        return {t: parse_tx(bytes.fromhex(r))[0] for t, r in zip(part, raws) if r}

    found = {}
    for result in await asyncio.gather(*map(fetch, parts)):
        found.update(result)
    return found


def total_out(tx: Tx) -> int:
    return sum(o.value for o in tx.outputs)


def net_change(tx: Tx, previous: dict[str, Tx], address: str) -> int | None:
    """What the transaction adds to (or takes from) the address, or None if unknown."""
    change = sum(o.value for o in tx.outputs if script_address(o.script) == address)
    for txid, n in tx.inputs:
        if txid not in previous:
            return None
        spent = previous[txid].outputs[n]
        if script_address(spent.script) == address:
            change -= spent.value
    return change


async def address_changes(txids, address: str) -> dict[str, int]:
    txs = await fetch_txs(txids)
    needed: set[str] = set()
    for tx in sorted(txs.values(), key=lambda tx: len(tx.inputs)):
        more = needed | {t for t, _ in tx.inputs}
        if len(more) > MAX_PREVIOUS:
            break
        needed = more
    previous = await fetch_txs(needed)
    changes = {t: net_change(tx, previous, address) for t, tx in txs.items()}
    return {t: c for t, c in changes.items() if c is not None}


def miner_address(coinbase_outputs: list[bytes]) -> str | None:
    """The first address a block's reward is paid to."""
    for script in coinbase_outputs:
        address = None if is_unspendable(script) else script_address(script)
        if address:
            return address
    return None


async def latest_transactions(blocks: list[dict], limit: int = 10) -> list[dict]:
    """Newest payments: waiting ones, then those in the given blocks. No mining rewards."""
    pending = []
    if (await rpc.getmempoolinfo())["size"] <= 1000:  # keep the reply small
        pending = [{"txid": t, "time": m["time"], "height": None}
                   for t, m in (await rpc.getrawmempool(True)).items()]
    mined = [{"txid": t, "time": b["time"], "height": b["height"]} for b in blocks for t in b["tx"][1:]]
    rows = sorted(pending + mined, key=lambda r: -r["time"])[:limit]
    txs = await fetch_txs(r["txid"] for r in rows)
    return [{**r, "amount_sat": total_out(txs[r["txid"]])} for r in rows if r["txid"] in txs]
