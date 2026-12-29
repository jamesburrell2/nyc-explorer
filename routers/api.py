"""JSON API endpoints — for external integrations and AJAX."""
import asyncio
from fastapi import APIRouter, HTTPException

from clients import rpc
from clients.electrumx import (
    get_balance,
    get_history,
    ElectrumXError,
    ElectrumXUnavailable,
)
from db.chain import address_script
from db.indexer import get_indexer_status, get_rich_list, search_op_returns
from pages import clamp, is_hash
from routers.network import known_nodes
from routers.op_return import MAX_PAGE, query_problem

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


def _check_address(address: str) -> None:
    try:
        address_script(address)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid address")


@router.get("/block/{identifier}")
async def api_block(identifier: str):
    try:
        if identifier.isascii() and identifier.isdigit() and len(identifier) < 10:
            block = await rpc.getblock(int(identifier), 1)
        elif is_hash(identifier):
            block = await rpc.getblock(identifier, 1)
        else:
            raise HTTPException(status_code=400, detail="Invalid block height or hash")
        return block
    except rpc.RPCError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/tx/{txid}")
async def api_tx(txid: str):
    if not is_hash(txid):
        raise HTTPException(status_code=400, detail="Invalid txid")
    try:
        return await rpc.getrawtransaction(txid, verbose=True)
    except rpc.RPCError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/address/{address}/balance")
async def api_balance(address: str):
    _check_address(address)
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
    _check_address(address)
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
    return await get_rich_list(limit)


@router.get("/nodes")
async def api_nodes():
    return await known_nodes()


@router.get("/op-return")
async def api_op_return(q: str = "", limit: int = 25, page: int = 1):
    q = q.strip()
    problem = query_problem(q)
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    limit = clamp(limit, 100)
    return await search_op_returns(q, limit, (clamp(page, MAX_PAGE) - 1) * limit)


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
