# nyc-explorer

The NewYorkCoin (NYC) block explorer behind
[explorer.paywith.nyc](https://explorer.paywith.nyc).

It is a Python (FastAPI) web app that shows blocks, transactions, addresses,
network nodes, mining statistics, a rich list and market data.

## What it needs

- Linux and Python 3.10 or newer (the node crawler uses `fcntl`).
- A synced [`nycd`](https://github.com/jamesburrell2/newyorkcoin_v2) with
  `txindex=1` and its RPC port reachable from this machine only.
- An ElectrumX server for NYC, used for address balances and history.

## Run it

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
cp .env.example .env     # then edit it
chmod 600 .env
venv/bin/uvicorn main:app --host 127.0.0.1 --port 8005
```

Settings are read from `.env` or from environment variables. See
[`config.py`](config.py) for the full list. `.env` holds the node login, so never
commit it.

| Setting | Meaning |
|---|---|
| `RPC_URL` | Node address with its login, `http://user:password@127.0.0.1:17021/` |
| `ELECTRUMX_HOST`, `ELECTRUMX_PORT`, `ELECTRUMX_SSL` | ElectrumX server |
| `DB_PATH` | SQLite file for the rich list, charts and known nodes |
| `CRAWLER_SEEDS` | Optional starting nodes for the crawler, `ip,ip:port` |

[`deploy/`](deploy) has the systemd unit, the nginx site and a deploy script for
explorer.paywith.nyc. Read the script before using it: it deletes files on the
server that are not in this folder.

## JSON API

`/api/stats`, `/api/block/{height or hash}`, `/api/tx/{txid}`,
`/api/address/{address}/balance`, `/api/address/{address}/history`,
`/api/richlist`, `/api/peers`, `/api/indexer/status`

## Outside services

The network page sends node IP addresses to ip-api.com, over plain HTTP, to place
them on the map. The markets page reads prices from CoinGecko. Visitors' browsers
load fonts from Google, map tiles from CARTO, and scripts from jsDelivr and unpkg.
