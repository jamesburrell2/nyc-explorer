import asyncio

import pytest
from aiohttp import web

from clients import rpc


def run_with_node(handler, check, monkeypatch):
    async def main():
        app = web.Application()
        app.router.add_post("/", handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        monkeypatch.setattr(rpc, "_rpc_url", f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/")
        monkeypatch.setattr(rpc, "_session", None)
        try:
            await check()
        finally:
            await rpc.close_session()
            await runner.cleanup()
    asyncio.run(main())


def test_busy_node_raises_rpc_error(monkeypatch):
    async def busy(request):
        return web.Response(status=503, text="Work queue depth exceeded")

    async def check():
        with pytest.raises(rpc.RPCError):
            await rpc.call("getblockcount")
        with pytest.raises(rpc.RPCError):
            await rpc.batch([("getblockcount", [])])
    run_with_node(busy, check, monkeypatch)


def test_requests_do_not_flood_the_node(monkeypatch):
    now = most = 0

    async def slow(request):
        nonlocal now, most
        now += 1
        most = max(most, now)
        await asyncio.sleep(0.02)
        now -= 1
        return web.json_response({"result": 1, "error": None, "id": 1})

    async def check():
        await asyncio.gather(*(rpc.call("getblockcount") for _ in range(40)))
        assert most <= rpc.MAX_CONNECTIONS
    run_with_node(slow, check, monkeypatch)


def test_batch_can_skip_missing_items(monkeypatch):
    async def node(request):
        return web.json_response([{"id": 1, "result": "b", "error": None},
                                  {"id": 0, "result": None, "error": {"code": -5, "message": "no such tx"}}])

    async def check():
        assert await rpc.batch([("x", []), ("x", [])], skip_errors=True) == [None, "b"]
        with pytest.raises(rpc.RPCError):
            await rpc.batch([("x", []), ("x", [])])
    run_with_node(node, check, monkeypatch)
