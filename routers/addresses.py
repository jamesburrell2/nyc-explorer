"""Address detail page — balance + transaction history."""
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse

from clients import rpc
from db.chain import address_script, script_address
from db.indexer import get_indexed_balance
from pages import clamp, templates
from txview import address_changes
from clients.electrumx import (
    get_address,
    ElectrumXError,
    ElectrumXUnavailable,
)

router = APIRouter()

PAGE_SIZE = 25
MAX_UTXOS_SHOWN = 100


@router.get("/address/{address}", response_class=HTMLResponse)
async def address_detail(request: Request, address: str, page: int = 1):
    try:
        script = address_script(address)
    except ValueError:
        raise HTTPException(status_code=400, detail="This is not a valid NewYorkCoin address")

    electrumx_available = True
    history_too_large = False
    utxos_unavailable = False
    balance_confirmed = 0.0
    balance_unconfirmed = 0.0
    history: list[dict] = []
    unspent: list[dict] = []

    try:
        bal, hist, unsp = await get_address(address)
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

    # The index also counts early mining rewards, which ElectrumX leaves out.
    indexed = await get_indexed_balance(address)
    if indexed is not None:
        balance_confirmed = indexed / 1e8

    total_tx = len(history)
    total_pages = max(1, (total_tx + PAGE_SIZE - 1) // PAGE_SIZE)
    page = clamp(page, total_pages)
    # Paginate history
    start = (page - 1) * PAGE_SIZE
    # ElectrumX lists the oldest first and the unconfirmed last.
    page_history = history[::-1][start: start + PAGE_SIZE]
    changes = await address_changes([h["tx_hash"] for h in page_history], script_address(script))

    # Enrich history with block timestamps
    enriched = []
    for item in page_history:
        entry = {**item, "change_sat": changes.get(item["tx_hash"])}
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
        request, "address.html",
        {"address": address,
            "balance_confirmed": balance_confirmed,
            "balance_unconfirmed": balance_unconfirmed,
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
