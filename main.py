"""NewYorkCoin Block Explorer — FastAPI application."""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from clients import rpc as rpc_client
from clients import electrumx as electrumx_client
from db.database import init_schema, close_db
from db.indexer import run_indexer
from db.crawler import run_crawler
from routers import home, blocks, transactions, addresses, network, richlist, markets, search, api
from config import settings

logging.basicConfig(level=logging.DEBUG if settings.DEBUG else logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s — %(message)s")
logger = logging.getLogger("nyc-explorer")

_indexer_task: asyncio.Task | None = None
_crawler_task: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _indexer_task
    logger.info("Starting NYC Explorer")
    await init_schema()
    _indexer_task = asyncio.create_task(run_indexer(), name="utxo-indexer")
    _crawler_task = asyncio.create_task(run_crawler(), name="p2p-crawler")
    yield
    logger.info("Shutting down NYC Explorer")
    if _indexer_task:
        _indexer_task.cancel()
        try:
            await _indexer_task
        except asyncio.CancelledError:
            pass
    if _crawler_task:
        _crawler_task.cancel()
        try:
            await _crawler_task
        except asyncio.CancelledError:
            pass
    await rpc_client.close_session()
    await electrumx_client.close_client()
    await close_db()


app = FastAPI(
    title="NewYorkCoin Explorer",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory="static"), name="static")

templates = Jinja2Templates(directory="templates")

# ── Routers ──────────────────────────────────────────────────────────────────
app.include_router(home.router)
app.include_router(blocks.router)
app.include_router(transactions.router)
app.include_router(addresses.router)
app.include_router(network.router)
app.include_router(richlist.router)
app.include_router(markets.router)
app.include_router(search.router)
app.include_router(api.router)


# ── Error handlers ────────────────────────────────────────────────────────────
@app.exception_handler(404)
async def not_found(request: Request, exc):
    return templates.TemplateResponse(
        "404.html",
        {"request": request, "detail": "Page not found"},
        status_code=404,
    )


@app.exception_handler(500)
async def server_error(request: Request, exc):
    logger.exception("Unhandled 500: %s", exc)
    return templates.TemplateResponse(
        "404.html",
        {"request": request, "detail": "Internal server error — please try again."},
        status_code=500,
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        reload=settings.DEBUG,
    )
