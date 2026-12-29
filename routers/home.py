"""Home page — latest blocks + network stats banner."""
import asyncio
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from clients import rpc
from pages import templates
from txview import latest_transactions

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def home(request: Request):
    blockchain, mining, mempool, blocks = await asyncio.gather(
        rpc.getblockchaininfo(),
        rpc.getmininginfo(),
        rpc.getmempoolinfo(),
        rpc.getlatest_blocks(10),
    )
    return templates.TemplateResponse(
        request, "index.html",
        {"blockchain": blockchain,
            "mining": mining,
            "mempool": mempool,
            "blocks": blocks,
            "txs": await latest_transactions(blocks),
        },
    )
