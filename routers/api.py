"""JSON API endpoints — for external integrations and AJAX."""
import asyncio
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from clients import rpc
from clients.electrumx import (
    get_balance,
    get_history,
    ElectrumXError,
    ElectrumXUnavailable,
)
from db.indexer import get_indexer_status, get_rich_list

router = APIRouter(prefix="/api")


@router.get("/stats")
async def stats():
    blockchain, mining, mempool, netinfo = await asyncio.gather(
        rpc.getblockchaininfo(),
        rpc.getmininginfo(),
        rpc.getmempoolinfo(),
        rpc.getnetworkinfo(),
    )
    return {
        "height": blockchain["blocks"],
        "difficulty": blockchain["difficulty"],
        "hashrate": mining.get("networkhashps", 0),
        "mempool_tx": mempool["size"],
        "mempool_bytes": mempool["bytes"],
        "connections": netinfo["connections"],
        "chain": blockchain["chain"],
    }


@router.get("/block/{identifier}")
async def api_block(identifier: str):
    try:
        if identifier.isdigit():
            block = await rpc.getblock(int(identifier), 1)
        else:
            block = await rpc.getblock(identifier, 1)
        return block
    except rpc.RPCError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/tx/{txid}")
async def api_tx(txid: str):
    try:
        return await rpc.getrawtransaction(txid, verbose=True)
    except rpc.RPCError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/address/{address}/balance")
async def api_balance(address: str):
    try:
        bal = await get_balance(address)
        return {"address": address, "confirmed": bal["confirmed"], "unconfirmed": bal["unconfirmed"]}
    except ElectrumXError:
        raise HTTPException(status_code=502, detail="ElectrumX could not answer this request")
    except ElectrumXUnavailable:
        try:
            scan = await rpc.scantxoutset(address)
            return {
                "address": address,
                "confirmed": int(scan.get("total_amount", 0) * 1e8),
                "unconfirmed": 0,
                "source": "scantxoutset",
            }
        except rpc.RPCError as e:
            raise HTTPException(status_code=503, detail=str(e))


@router.get("/address/{address}/history")
async def api_history(address: str):
    try:
        history = await get_history(address)
        return {"address": address, "history": history}
    except ElectrumXError:
        raise HTTPException(
            status_code=413,
            detail="This address has too many transactions to list",
        )
    except ElectrumXUnavailable:
        raise HTTPException(status_code=503, detail="ElectrumX unavailable")


@router.get("/richlist")
async def api_richlist(limit: int = 100):
    if limit > 500:
        limit = 500
    return await get_rich_list(limit)


@router.get("/indexer/status")
async def api_indexer_status():
    return await get_indexer_status()


@router.get("/peers")
async def api_peers():
    peers = await rpc.getpeerinfo()
    return [
        {
            "addr": p["addr"],
            "subver": p.get("subver", "?"),
            "inbound": p["inbound"],
            "synced_headers": p.get("synced_headers", -1),
            "synced_blocks": p.get("synced_blocks", -1),
        }
        for p in peers
    ]
