import asyncio
import json
import time

import pytest

from clients import electrumx


def test_requests_are_sent_together_and_matched_by_id(monkeypatch):
    async def serve(reader, writer):
        async def answer(req):
            await asyncio.sleep(0 if req["method"] in ("server.version", "fast") else 0.3)
            reply = {"id": req["id"], "result": req["method"]}
            if req["method"] == "bad":
                reply = {"id": req["id"], "error": {"message": "history too large"}}
            writer.write((json.dumps(reply) + "\n").encode())
        while line := await reader.readline():
            asyncio.get_running_loop().create_task(answer(json.loads(line)))
        writer.close()

    async def main():
        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        monkeypatch.setattr(electrumx.settings, "ELECTRUMX_SSL", False)
        monkeypatch.setattr(electrumx.settings, "ELECTRUMX_HOST", "127.0.0.1")
        monkeypatch.setattr(electrumx.settings, "ELECTRUMX_PORT", server.sockets[0].getsockname()[1])
        client = electrumx.ElectrumXClient()
        start = time.monotonic()
        a, bad, fast = await client.call_many([("slow", []), ("bad", []), ("fast", [])])
        assert (a, fast) == ("slow", "fast") and isinstance(bad, electrumx.ElectrumXError)
        assert time.monotonic() - start < 0.55
        with pytest.raises(electrumx.ElectrumXError):
            await client.call("bad", [])
        assert await client.call("fast", []) == "fast"
        await client.close()
        server.close()
    asyncio.run(main())
