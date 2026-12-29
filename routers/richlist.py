"""Rich list page — top addresses by balance."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from db.indexer import get_rich_list, get_indexer_status
from config import settings

router = APIRouter()
templates = Jinja2Templates(directory="templates")


@router.get("/richlist", response_class=HTMLResponse)
async def rich_list(request: Request):
    top = await get_rich_list(100)
    status = await get_indexer_status()
    total_supply = settings.NETWORK_TOTAL_SUPPLY

    entries = []
    for rank, row in enumerate(top, 1):
        balance_nyc = row["balance_sat"] / 1e8
        pct = (balance_nyc / total_supply * 100) if total_supply > 0 else 0
        entries.append(
            {
                "rank": rank,
                "address": row["address"],
                "balance_nyc": balance_nyc,
                "balance_sat": row["balance_sat"],
                "tx_count": row["tx_count"],
                "pct": round(pct, 6),
            }
        )

    return templates.TemplateResponse(
        "richlist.html",
        {
            "request": request,
            "entries": entries,
            "indexer_status": status,
        },
    )
