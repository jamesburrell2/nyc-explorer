"""Home page — latest blocks + network stats banner."""
import asyncio
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from clients import rpc

router = APIRouter()
templates = Jinja2Templates(directory="templates")


@router.get("/", response_class=HTMLResponse)
async def home(request: Request):
    blockchain, mining, mempool, blocks = await asyncio.gather(
        rpc.getblockchaininfo(),
        rpc.getmininginfo(),
        rpc.getmempoolinfo(),
        rpc.getlatest_blocks(10),
    )
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "blockchain": blockchain,
            "mining": mining,
            "mempool": mempool,
            "blocks": blocks,
        },
    )
