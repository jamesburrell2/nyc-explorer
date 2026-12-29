"""Search router — dispatches to block/tx/address."""
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, HTMLResponse
from fastapi.templating import Jinja2Templates

from clients import rpc

router = APIRouter()
templates = Jinja2Templates(directory="templates")


@router.get("/search", response_class=HTMLResponse)
async def search(request: Request, q: str = ""):
    q = q.strip()
    if not q:
        return RedirectResponse("/")

    # Block height
    if q.isdigit():
        return RedirectResponse(f"/block/{q}")

    # Block hash or txid (64-char hex)
    if len(q) == 64 and all(c in "0123456789abcdefABCDEF" for c in q.lower()):
        # Try block first, then tx
        try:
            await rpc.getblock(q, 1)
            return RedirectResponse(f"/block/{q}")
        except rpc.RPCError:
            pass
        return RedirectResponse(f"/tx/{q.lower()}")

    # Address (base58, 25-35 chars)
    valid_b58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    if 25 <= len(q) <= 35 and all(c in valid_b58 for c in q):
        return RedirectResponse(f"/address/{q}")

    return templates.TemplateResponse(
        "404.html",
        {"request": request, "detail": f"No results found for: {q}"},
        status_code=404,
    )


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
        "extraction.html",
        {
            "request": request,
            "mining": mining,
            "blockchain": blockchain,
            "diff_history": diff_history,
        },
    )
