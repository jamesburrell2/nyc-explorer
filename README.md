# nyc-explorer

The NewYorkCoin (NYC) block explorer behind
[explorer.paywith.nyc](https://explorer.paywith.nyc).

It is a Python (FastAPI) web app that shows blocks, transactions, addresses,
network nodes, mining statistics, a rich list, OP_RETURN data and market data.

## What it needs

- Linux and Python 3.11 or newer.
- A synced [`nycd`](https://github.com/jamesburrell2/newyorkcoin_v2) with
  `txindex=1` and its RPC port reachable from this machine only.
- An ElectrumX server for NYC, used for address history.

Each worker sends the node at most six requests at a time, so page visits cannot fill
its request queue, which Electrum and Rosetta share.

## Build the index

The index holds exact balances, OP_RETURN data and recent block history. Starting
from an empty one means reading 13 million blocks over RPC, so build it from a
snapshot of the node's coins instead. It takes a few minutes and about 40 MB:

```bash
nyc-cli dumptxoutset utxo.dat
python tools/scan_op_returns.py /path/to/.newyorkcoin/blocks op.jsonl
python tools/build_index.py utxo.dat op.jsonl /var/lib/nyc-explorer/explorer.db
```

The explorer then follows the chain by itself, including reorgs of up to 2,880
blocks. It stops at the first MWEB block (15,000,000 at the earliest), whose format
it does not read yet.

## Run it

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
cp .env.example .env     # then edit it
chmod 600 .env
venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8005
```

Settings are read from `.env` or from environment variables. See
[`config.py`](config.py) for the full list. `.env` holds the node login, so never
commit it.

| Setting | Meaning |
|---|---|
| `RPC_URL` | Node address with its login, `http://user:password@127.0.0.1:17021/` |
| `ELECTRUMX_HOST`, `ELECTRUMX_PORT`, `ELECTRUMX_SSL` | ElectrumX server |
| `DB_PATH` | SQLite file for the index and known nodes |
| `CRAWLER_SEEDS` | Optional starting nodes for the crawler, `ip,ip:port` |

[`deploy/`](deploy) has the systemd unit, the nginx site and a deploy script for
explorer.paywith.nyc. Read the script before using it: it deletes files on the
server that are not in this folder.

## JSON API

`/api/stats`, `/api/block/{height or hash}`, `/api/tx/{txid}`,
`/api/address/{address}/balance`, `/api/address/{address}/history`,
`/api/richlist?limit=`, `/api/op-return?q=&limit=&page=`, `/api/nodes`,
`/api/peers`, `/api/indexer/status`

## OP_RETURN search

Searches text (ignoring case) and hex, at least three characters. The search box
at the top falls back to it when the text is not a block, transaction or address.
Only mined transactions are included.

## Node discovery

Like Bitnodes, the crawler asks every node it reaches for more addresses. Dogecoin
and other coins share NYC's network magic, so only clients that call themselves
NewYorkCoin are listed. Firewalled nodes accept no connections and are only seen
while connected to our node, so its `maxconnections` limits how many show up.

## Tests

```bash
pip install -r requirements-dev.txt && python -m pytest
```

## Outside services

Node IP addresses are sent to ip-api.com, over plain HTTP, to place them on the
map; each is looked up once and then kept for 30 days. The markets page reads
prices from CoinGecko. Visitors' browsers load fonts from Google, map tiles from
OpenStreetMap, and scripts from jsDelivr and unpkg.
