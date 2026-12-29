"""Transaction detail page."""
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from clients import rpc

router = APIRouter()
templates = Jinja2Templates(directory="templates")


@router.get("/tx/{txid}", response_class=HTMLResponse)
async def tx_detail(request: Request, txid: str):
    if len(txid) != 64 or not all(c in "0123456789abcdefABCDEF" for c in txid):
        raise HTTPException(status_code=400, detail="Invalid txid")
    try:
        tx = await rpc.getrawtransaction(txid, verbose=True)
    except rpc.RPCError as e:
        raise HTTPException(status_code=404, detail=str(e))

    tip = await rpc.getblockcount()
    confirmations = 0
    block = None
    if tx.get("blockhash"):
        try:
            block = await rpc.getblock(tx["blockhash"], 1)
            confirmations = tip - block["height"] + 1
        except rpc.RPCError:
            pass

    # Resolve input values by fetching previous transactions
    total_in = 0.0
    total_out = sum(v["value"] for v in tx.get("vout", []))
    is_coinbase = any("coinbase" in vin for vin in tx.get("vin", []))

    if not is_coinbase:
        prev_txids = {vin["txid"] for vin in tx["vin"] if "txid" in vin}
        prev_txs: dict[str, dict] = {}
        for ptxid in prev_txids:
            try:
                prev_txs[ptxid] = await rpc.getrawtransaction(ptxid, verbose=True)
            except rpc.RPCError:
                pass

        for vin in tx["vin"]:
            if "txid" in vin and vin["txid"] in prev_txs:
                prev = prev_txs[vin["txid"]]
                vout_data = prev["vout"][vin["vout"]]
                vin["prev_value"] = vout_data["value"]
                vin["prev_address"] = (
                    vout_data["scriptPubKey"].get("addresses", [None])[0]
                    or vout_data["scriptPubKey"].get("address")
                )
                total_in += vout_data["value"]
            else:
                vin["prev_value"] = None
                vin["prev_address"] = None

    fee = round(total_in - total_out, 8) if not is_coinbase and total_in > 0 else 0.0

    return templates.TemplateResponse(
        "tx.html",
        {
            "request": request,
            "tx": tx,
            "block": block,
            "confirmations": confirmations,
            "total_in": total_in,
            "total_out": total_out,
            "fee": fee,
            "is_coinbase": is_coinbase,
        },
    )
