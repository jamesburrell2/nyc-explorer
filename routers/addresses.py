"""Address detail page — balance + transaction history."""
import asyncio
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from clients import rpc
from clients.electrumx import (
    get_balance,
    get_history,
    get_unspent,
    ElectrumXError,
    ElectrumXUnavailable,
)

router = APIRouter()
templates = Jinja2Templates(directory="templates")

PAGE_SIZE = 25
MAX_UTXOS_SHOWN = 100


def _is_valid_address(address: str) -> bool:
    if not (25 <= len(address) <= 35):
        return False
    valid_chars = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    return all(c in valid_chars for c in address)


@router.get("/address/{address}", response_class=HTMLResponse)
async def address_detail(request: Request, address: str, page: int = 1):
    if not _is_valid_address(address):
        raise HTTPException(status_code=400, detail="Invalid address")

    electrumx_available = True
    history_too_large = False
    utxos_unavailable = False
    balance_confirmed = 0.0
    balance_unconfirmed = 0.0
    history: list[dict] = []
    unspent: list[dict] = []

    try:
        bal, hist, unsp = await asyncio.gather(
            get_balance(address),
            get_history(address),
            get_unspent(address),
            return_exceptions=True,
        )
        # Very busy addresses can exceed ElectrumX's history limit. The balance is
        # still correct, so show it rather than failing the whole page.
        if isinstance(hist, ElectrumXError):
            hist, history_too_large = [], True
        if isinstance(unsp, ElectrumXError):
            unsp, utxos_unavailable = [], True
        for result in (bal, hist, unsp):
            if isinstance(result, BaseException):
                raise result
        balance_confirmed = bal["confirmed"] / 1e8
        balance_unconfirmed = bal["unconfirmed"] / 1e8
        history = hist
        unspent = unsp
    except ElectrumXUnavailable:
        electrumx_available = False
        # Fallback: scantxoutset (slow, ~5-10s but works)
        try:
            scan = await rpc.scantxoutset(address)
            balance_confirmed = scan.get("total_amount", 0.0)
            unspent = [
                {
                    "tx_hash": u["txid"],
                    "tx_pos": u["vout"],
                    "value": int(u["amount"] * 1e8),
                    "height": u.get("height", 0),
                }
                for u in scan.get("unspents", [])
            ]
        except rpc.RPCError:
            pass

    total_tx = len(history)
    # Paginate history
    start = (page - 1) * PAGE_SIZE
    page_history = history[start: start + PAGE_SIZE]
    total_pages = max(1, (total_tx + PAGE_SIZE - 1) // PAGE_SIZE)

    # Enrich history with block timestamps
    enriched = []
    for item in page_history:
        entry = dict(item)
        if item.get("height", 0) > 0:
            try:
                bh = await rpc.getblockhash(item["height"])
                blk = await rpc.getblock(bh, 1)
                entry["time"] = blk.get("time")
            except rpc.RPCError:
                entry["time"] = None
        else:
            entry["time"] = None
        enriched.append(entry)

    return templates.TemplateResponse(
        "address.html",
        {
            "request": request,
            "address": address,
            "balance_confirmed": balance_confirmed,
            "balance_unconfirmed": balance_unconfirmed,
            "total_received": balance_confirmed,  # approximation without full index
            "history": enriched,
            "unspent": unspent[:MAX_UTXOS_SHOWN],
            "total_utxos": len(unspent),
            "history_too_large": history_too_large,
            "utxos_unavailable": utxos_unavailable,
            "total_tx": total_tx,
            "page": page,
            "total_pages": total_pages,
            "electrumx_available": electrumx_available,
        },
    )
