"""Search router — dispatches to block, transaction, address or OP_RETURN data."""
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, HTMLResponse

from clients import rpc
from db.chain import address_script
from pages import is_hash, templates

router = APIRouter()


async def _exists(method: str, *params) -> bool:
    try:
        await rpc.call(method, *params)
        return True
    except rpc.RPCError:
        return False


@router.get("/search", response_class=HTMLResponse)
async def search(q: str = ""):
    """Go to the block, transaction or address; otherwise search OP_RETURN data."""
    q = q.strip()
    if not q:
        return RedirectResponse("/")
    if q.isascii() and q.isdigit() and len(q) < 10 and int(q) <= await rpc.getblockcount():
        return RedirectResponse(f"/block/{int(q)}")
    if is_hash(q):
        if await _exists("getblockheader", q.lower()):
            return RedirectResponse(f"/block/{q.lower()}")
        if await _exists("getrawtransaction", q.lower(), False):
            return RedirectResponse(f"/tx/{q.lower()}")
    try:
        address_script(q)
        return RedirectResponse(f"/address/{q}")
    except ValueError:
        return RedirectResponse("/op-return?" + urlencode({"q": q}))


@router.get("/extraction", response_class=HTMLResponse)
async def extraction(request: Request):
    """Mining/extraction stats page."""
    import asyncio
    from db.database import get_db

    mining, blockchain = await asyncio.gather(
        rpc.getmininginfo(),
        rpc.getblockchaininfo(),
    )

    db = await get_db()
    async with db.execute(
        "SELECT height, time, difficulty, hashrate FROM difficulty_history ORDER BY height DESC LIMIT 2016"
    ) as cur:
        rows = await cur.fetchall()
    diff_history = [dict(r) for r in reversed(rows)]

    return templates.TemplateResponse(
        request, "extraction.html",
        {"mining": mining,
            "blockchain": blockchain,
            "diff_history": diff_history,
        },
    )
