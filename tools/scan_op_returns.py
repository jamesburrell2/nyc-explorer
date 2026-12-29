"""One-off: list every OP_RETURN output in the node's block files as JSON lines.

Usage: python tools/scan_op_returns.py BLOCKS_DIR OUT_FILE [PROCESSES]
Blocks that did not end up in the main chain are included; build_index.py drops them.
"""
import glob
import json
import multiprocessing
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from db.chain import WITNESS_COMMITMENT, op_return_data, parse_block  # noqa: E402

MAGIC = b"\xc0\xc0\xc0\xc0"


def scan(path):
    with open(path, "rb") as f:
        raw = f.read()
    rows, blocks, bad, o = [], 0, 0, raw.find(MAGIC)
    while o >= 0 and o + 8 <= len(raw):
        size = int.from_bytes(raw[o + 4:o + 8], "little")
        try:
            block = parse_block(raw[o + 8:o + 8 + size])
        except (ValueError, IndexError):
            bad += 1
            o = raw.find(MAGIC, o + 1)
            continue
        blocks += 1
        for position, tx in enumerate(block.txs):
            for n, out in enumerate(tx.outputs):
                data = op_return_data(out.script)
                if data and not (position == 0 and data.startswith(WITNESS_COMMITMENT)):
                    rows.append((block.hash, block.time, position, tx.txid, n, data.hex()))
        o = raw.find(MAGIC, o + 8 + size)
    return path, blocks, bad, rows


if __name__ == "__main__":
    files = sorted(glob.glob(os.path.join(sys.argv[1], "blk*.dat")))
    total = found = 0
    with open(sys.argv[2], "w") as out, multiprocessing.Pool(int(sys.argv[3]) if len(sys.argv) > 3 else 2) as pool:
        for path, blocks, bad, rows in pool.imap_unordered(scan, files):
            total, found = total + blocks, found + len(rows)
            out.writelines(json.dumps(r) + "\n" for r in rows)
            print(os.path.basename(path), blocks, "blocks,", len(rows), "found,", bad, "unreadable", flush=True)
    print("DONE", total, "blocks,", found, "OP_RETURN outputs", flush=True)
