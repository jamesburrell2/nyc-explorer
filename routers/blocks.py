"""Block list and block detail pages."""
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse

from clients import rpc
from pages import clamp, is_hash, templates
from txview import miner_address

router = APIRouter()

PAGE_SIZE = 25


@router.get("/blocks", response_class=HTMLResponse)
async def block_list(request: Request, page: int = 1):
    tip = await rpc.getblockcount()
    total_pages = (tip // PAGE_SIZE) + 1
    page = clamp(page, total_pages)
    start_height = tip - (page - 1) * PAGE_SIZE
    count = min(PAGE_SIZE, start_height + 1)
    heights = range(start_height, start_height - count, -1)
    hashes = await rpc.batch([("getblockhash", [h]) for h in heights])
    blocks = await rpc.batch([("getblock", [h, 1]) for h in hashes])

    return templates.TemplateResponse(
        request, "blocks.html",
        {"blocks": blocks,
            "page": page,
            "total_pages": total_pages,
            "tip": tip,
        },
    )


@router.get("/block/{identifier}", response_class=HTMLResponse)
async def block_detail(request: Request, identifier: str):
    try:
        # Accept height (integer) or hash (64-char hex)
        if identifier.isascii() and identifier.isdigit() and len(identifier) < 10:
            block = await rpc.getblock(int(identifier), 2)
        elif is_hash(identifier):
            block = await rpc.getblock(identifier, 2)
        else:
            raise HTTPException(status_code=400, detail="Invalid block identifier")
    except rpc.RPCError as e:
        raise HTTPException(status_code=404, detail=str(e))

    tip = await rpc.getblockcount()
    confirmations = tip - block["height"] + 1

    try:
        stats = await rpc.call("getblockstats", block["hash"], ["subsidy", "totalfee", "total_out"])
    except rpc.RPCError:
        stats = None  # not available for the first block
    miner = miner_address([bytes.fromhex(v["scriptPubKey"]["hex"]) for v in block["tx"][0]["vout"]])

    return templates.TemplateResponse(
        request, "block.html",
        {"block": block,
            "stats": stats,
            "miner": miner,
            "confirmations": confirmations,
            "tip": tip,
        },
    )
