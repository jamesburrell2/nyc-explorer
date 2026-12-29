"""Block list and block detail pages."""
from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from clients import rpc

router = APIRouter()
templates = Jinja2Templates(directory="templates")

PAGE_SIZE = 25


@router.get("/blocks", response_class=HTMLResponse)
async def block_list(request: Request, page: int = 1):
    tip = await rpc.getblockcount()
    start_height = tip - (page - 1) * PAGE_SIZE
    count = min(PAGE_SIZE, start_height + 1)
    if count <= 0:
        blocks = []
    else:
        end_height = start_height - count + 1
        heights = range(start_height, end_height - 1, -1)
        hashes = await rpc.batch([("getblockhash", [h]) for h in heights])
        blocks = await rpc.batch([("getblock", [h, 1]) for h in hashes])

    total_pages = (tip // PAGE_SIZE) + 1
    return templates.TemplateResponse(
        "blocks.html",
        {
            "request": request,
            "blocks": blocks,
            "page": page,
            "total_pages": total_pages,
            "tip": tip,
        },
    )


@router.get("/block/{identifier}", response_class=HTMLResponse)
async def block_detail(request: Request, identifier: str):
    try:
        # Accept height (integer) or hash (64-char hex)
        if identifier.isdigit():
            block = await rpc.getblock(int(identifier), 2)
        elif len(identifier) == 64 and all(c in "0123456789abcdefABCDEF" for c in identifier):
            block = await rpc.getblock(identifier, 2)
        else:
            raise HTTPException(status_code=400, detail="Invalid block identifier")
    except rpc.RPCError as e:
        raise HTTPException(status_code=404, detail=str(e))

    tip = await rpc.getblockcount()
    confirmations = tip - block["height"] + 1

    return templates.TemplateResponse(
        "block.html",
        {
            "request": request,
            "block": block,
            "confirmations": confirmations,
            "tip": tip,
        },
    )
