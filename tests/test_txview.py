import asyncio

import txview
from db.chain import Tx, TxOut, address_script

A = "RAqy9g9PUkjb5c6TsBNjuYncrZX5y9bYVg"
MINE, OTHER = address_script(A), b"\x76\xa9\x14" + bytes(20) + b"\x88\xac"
BEFORE = {"p": Tx("p", [], [TxOut(100, MINE), TxOut(7, OTHER)])}


def test_net_change():
    spend = Tx("t", [("p", 0), ("p", 1)], [TxOut(60, OTHER), TxOut(30, MINE)])
    assert txview.net_change(spend, BEFORE, A) == -70
    assert txview.net_change(BEFORE["p"], {}, A) == 100
    assert txview.net_change(spend, {}, A) is None      # never guess


def test_miner_address():
    assert txview.miner_address([b"\x6a\x04abcd", MINE, OTHER]) == A
    assert txview.miner_address([b"\x6a"]) is None


def test_latest_transactions(monkeypatch):
    async def info():
        return {"size": 1}

    async def mempool(verbose):
        return {"new": {"time": 50}, "gone": {"time": 60}}

    async def fetch(txids):
        return {t: Tx(t, [], [TxOut(5, MINE), TxOut(6, OTHER)]) for t in txids if t != "gone"}
    monkeypatch.setattr(txview.rpc, "getmempoolinfo", info)
    monkeypatch.setattr(txview.rpc, "getrawmempool", mempool)
    monkeypatch.setattr(txview, "fetch_txs", fetch)
    rows = asyncio.run(txview.latest_transactions([{"time": 40, "height": 9, "tx": ["reward", "paid"]}]))
    assert [(r["txid"], r["height"], r["amount_sat"]) for r in rows] == [("new", None, 11), ("paid", 9, 11)]


def test_large_transactions_do_not_hide_the_others(monkeypatch):
    txs = {"big": Tx("big", [(f"b{i}", 0) for i in range(50)], [TxOut(1, MINE)]),
           "small": Tx("small", [("p", 0)], [TxOut(90, OTHER)])}

    async def fetch(txids):
        return {t: {**txs, **BEFORE}[t] for t in txids}
    monkeypatch.setattr(txview, "fetch_txs", fetch)
    monkeypatch.setattr(txview, "MAX_PREVIOUS", 10)
    assert asyncio.run(txview.address_changes(["big", "small"], A)) == {"small": -100}
