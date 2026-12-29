"""NewYorkCoin Block Explorer — FastAPI application."""
import asyncio
import logging
from contextlib import asynccontextmanager

import aiohttp
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from clients import electrumx as electrumx_client
from clients import rpc as rpc_client
from config import settings
from db.crawler import run_crawler
from db.database import close_db, init_schema
from db.indexer import run_indexer
from db.leader import wait_for_leadership
from pages import templates
from routers import (addresses, api, blocks, home, markets, network, op_return,
                     richlist, search, transactions)

logging.basicConfig(level=logging.DEBUG if settings.DEBUG else logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s — %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("nyc-explorer")


async def _background() -> None:
    lock = await wait_for_leadership()
    logger.info("This worker runs the indexer and the crawler")
    try:
        await asyncio.gather(run_indexer(), run_crawler())
    finally:
        lock.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting NYC Explorer")
    await asyncio.to_thread(init_schema)
    task = asyncio.create_task(_background(), name="background")
    yield
    logger.info("Shutting down NYC Explorer")
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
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


# ── Routers ──────────────────────────────────────────────────────────────────
app.include_router(home.router)
app.include_router(blocks.router)
app.include_router(transactions.router)
app.include_router(addresses.router)
app.include_router(network.router)
app.include_router(op_return.router)
app.include_router(richlist.router)
app.include_router(markets.router)
app.include_router(search.router)
app.include_router(api.router)


# ── Middleware ────────────────────────────────────────────────────────────────
class HeadAndHeaders:
    """Answer HEAD like GET (the server drops the body) and add security headers."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        if scope["method"] == "HEAD":
            scope = {**scope, "method": "GET"}

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []),
                                      (b"x-content-type-options", b"nosniff"),
                                      (b"x-frame-options", b"SAMEORIGIN"),
                                      (b"referrer-policy", b"strict-origin-when-cross-origin")]
            await send(message)

        await self.inner(scope, receive, send_with_headers)


app.add_middleware(HeadAndHeaders)


# ── Error handlers ────────────────────────────────────────────────────────────
def _error(request: Request, status: int, detail: str):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": detail}, status_code=status)
    return templates.TemplateResponse(request, "404.html", {"detail": detail, "status": status}, status_code=status)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    detail = "Page not found" if exc.detail == "Not Found" else str(exc.detail)
    return _error(request, exc.status_code, detail)


@app.exception_handler(rpc_client.RPCError)
@app.exception_handler(aiohttp.ClientError)
@app.exception_handler(asyncio.TimeoutError)
async def node_unavailable(request: Request, exc: Exception):
    logger.warning("Node unavailable: %s", type(exc).__name__)
    return _error(request, 503, "The NewYorkCoin node is busy or restarting. Please try again in a minute.")


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception):
    return _error(request, 500, "Internal server error — please try again.")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        reload=settings.DEBUG,
    )
