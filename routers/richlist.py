"""Rich list page — top addresses by balance."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from db.indexer import get_indexer_status, get_rich_list, get_supply_sat
from pages import templates

router = APIRouter()


@router.get("/richlist", response_class=HTMLResponse)
async def rich_list(request: Request):
    top = await get_rich_list(100)
    status = await get_indexer_status()
    supply = await get_supply_sat()

    entries = [
        {**row, "rank": rank, "pct": row["balance_sat"] / supply * 100 if supply else 0}
        for rank, row in enumerate(top, 1)
    ]

    return templates.TemplateResponse(
        request, "richlist.html",
        {"entries": entries,
            "indexer_status": status,
        },
    )
