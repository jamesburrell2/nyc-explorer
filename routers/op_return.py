"""OP_RETURN page — browse and search messages stored in the chain."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from db.index_store import MAX_QUERY, MIN_QUERY
from db.indexer import search_op_returns
from pages import clamp, templates

router = APIRouter()

PAGE_SIZE = 25
MAX_PAGE = 4000


def query_problem(query: str) -> str | None:
    if query and len(query) < MIN_QUERY:
        return f"Please enter at least {MIN_QUERY} characters."
    if len(query) > MAX_QUERY:
        return f"Please enter at most {MAX_QUERY} characters."
    return None


@router.get("/op-return", response_class=HTMLResponse)
async def op_return_page(request: Request, q: str = "", page: int = 1):
    q = q.strip()
    page = clamp(page, MAX_PAGE)
    problem = query_problem(q)
    # One extra row tells whether there is another page.
    rows = [] if problem else await search_op_returns(q, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE)
    return templates.TemplateResponse(request, "op_return.html", {
        "q": q, "page": page, "problem": problem,
        "rows": rows[:PAGE_SIZE], "more": len(rows) > PAGE_SIZE,
    }, status_code=400 if problem else 200)
