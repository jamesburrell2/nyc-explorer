"""Build a new index from a snapshot of the node's coins, in minutes.

  1. nyc-cli dumptxoutset utxo.dat
  2. python tools/scan_op_returns.py BLOCKS_DIR op.jsonl
  3. python tools/build_index.py utxo.dat op.jsonl NEW.db

Uses RPC_URL for the node. Run step 2 after step 1, so that no block is missed.
"""
import asyncio
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clients import rpc  # noqa: E402
from db import index_store as store  # noqa: E402
from db.chain import script_address  # noqa: E402

HISTORY = 2100  # blocks of difficulty history the charts need


def _uncompress_key(prefix: int, x: bytes) -> bytes:
    p = 2 ** 256 - 2 ** 32 - 977
    n = int.from_bytes(x, "big")
    y = pow(n ** 3 + 7, (p + 1) // 4, p)
    if y % 2 != prefix % 2:
        y = p - y
    return b"\x04" + x + y.to_bytes(32, "big")


def read_snapshot(path):
    """Yield (base_hash, coin_count), then (amount, script) for every coin."""
    with open(path, "rb") as f:
        b = f.read()
    yield b[31::-1].hex(), int.from_bytes(b[32:40], "little")
    o = 44

    def varint():
        nonlocal o
        n = 0
        while True:
            c = b[o]
            o += 1
            n = n << 7 | c & 0x7F
            if not c & 0x80:
                return n
            n += 1

    while o < len(b):
        o += 36   # transaction ID and output number
        varint()  # height and coinbase flag
        packed = varint()
        amount = 0
        if packed:
            packed, exponent = divmod(packed - 1, 10)
            if exponent < 9:
                packed, digit = divmod(packed, 9)
                amount = (packed * 10 + digit + 1) * 10 ** exponent
            else:
                amount = (packed + 1) * 10 ** 9
        kind = varint()
        size = {0: 20, 1: 20}.get(kind, 32 if kind < 6 else kind - 6)
        body, o = b[o:o + size], o + size
        if kind == 0:
            body = b"\x76\xa9\x14" + body + b"\x88\xac"
        elif kind == 1:
            body = b"\xa9\x14" + body + b"\x87"
        elif kind < 4:
            body = b"\x21" + bytes([kind]) + body + b"\xac"
        elif kind < 6:
            body = b"\x41" + _uncompress_key(kind, body) + b"\xac"
        yield amount, body


async def main(snapshot, op_file, target):
    if os.path.exists(target):
        sys.exit(f"{target} already exists")
    coins = read_snapshot(snapshot)
    base, expected = next(coins)
    balances, supply, count, other = defaultdict(lambda: [0, 0]), 0, 0, 0
    for amount, script in coins:
        supply, count = supply + amount, count + 1
        address = script_address(script)
        if address:
            balances[address][0] += amount
            balances[address][1] += 1
        else:
            other += amount
    if count != expected:
        sys.exit(f"the snapshot holds {count} coins but promises {expected}")
    height = (await rpc.call("getblockheader", base))["height"]
    print(f"height {height}, {count} coins, {len(balances)} addresses, "
          f"supply {supply / 1e8:.8f}, without an address {other / 1e8:.8f}", flush=True)

    with open(op_file) as f:
        rows = [json.loads(line) for line in f]
    hashes = sorted({r[0] for r in rows})
    heights = {}
    for i in range(0, len(hashes), 200):
        for h in await rpc.batch([("getblockheader", [x]) for x in hashes[i:i + 200]]):
            if h["confirmations"] > 0 and h["height"] <= height:
                heights[h["hash"]] = h["height"]
    # A block can be stored twice; the set keeps one copy of each output.
    kept = sorted({(heights[r[0]], r[2], r[4], r[1], r[3], r[5]) for r in rows if r[0] in heights})
    print(f"{len(kept)} of {len(rows)} OP_RETURN outputs are in the main chain", flush=True)

    db = store.connect(target)
    db.execute("BEGIN")
    db.executemany("INSERT INTO balances VALUES (?,?,?,?)",
                   [(a, sat, n, height) for a, (sat, n) in balances.items()])
    for h, _, vout, time, txid, data in kept:
        store.add_op_return(db, h, time, txid, vout, bytes.fromhex(data))
    first = max(0, height - HISTORY)
    for i in range(first, height + 1, 200):
        ids = await rpc.batch([("getblockhash", [h]) for h in range(i, min(i + 200, height + 1))])
        for h in await rpc.batch([("getblockheader", [x]) for x in ids]):
            store.add_history(db, h["height"], h["time"], int(h["bits"], 16))
    store._set_state(db, indexed_height=height, indexed_hash=base, supply_sat=supply)
    db.execute("COMMIT")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    await rpc.close_session()
    print("DONE", flush=True)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:4]))
