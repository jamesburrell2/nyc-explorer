"""Async TCP/SSL client for the ElectrumX JSON-RPC protocol.

ElectrumX uses newline-delimited JSON over a persistent TCP connection.
Each request: {"method": "...", "params": [...], "id": N}\\n
Each response: {"result": ..., "id": N}\\n  or  {"error": ..., "id": N}\\n

When ElectrumX is unavailable the client raises ElectrumXUnavailable.
Callers should catch this and fall back to nycd RPC.
"""
import asyncio
import hashlib
import json
import ssl
from typing import Any

from config import settings
from db.chain import address_script

def address_to_scripthash(address: str) -> str:
    """Convert an address to ElectrumX's script hash. Raises ValueError if invalid."""
    return hashlib.sha256(address_script(address)).digest()[::-1].hex()


# ── Client ───────────────────────────────────────────────────────────────────

# asyncio's default line limit is 64 KB, but busy addresses return replies of
# several MB on a single line. Exceeding the limit looked like an outage.
_MAX_REPLY_BYTES = 32 * 1024 * 1024


class ElectrumXUnavailable(Exception):
    """ElectrumX could not be reached or did not answer."""


class ElectrumXError(RuntimeError):
    """ElectrumX answered with an error, e.g. "history too large"."""


class ElectrumXClient:
    def __init__(self) -> None:
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self._id = 0
        self._connected = False
        self._server_version: Any = None

    async def connect(self) -> None:
        try:
            if settings.ELECTRUMX_SSL:
                ctx = ssl.create_default_context()
                if settings.ELECTRUMX_HOST in ("127.0.0.1", "localhost"):
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                self._reader, self._writer = await asyncio.wait_for(
                    asyncio.open_connection(
                        settings.ELECTRUMX_HOST,
                        settings.ELECTRUMX_PORT,
                        ssl=ctx,
                        limit=_MAX_REPLY_BYTES,
                    ),
                    timeout=3.0,
                )
            else:
                self._reader, self._writer = await asyncio.wait_for(
                    asyncio.open_connection(
                        settings.ELECTRUMX_HOST,
                        settings.ELECTRUMX_PORT,
                        limit=_MAX_REPLY_BYTES,
                    ),
                    timeout=3.0,
                )
            self._connected = True
            # ElectrumX 1.4+ requires server.version as the FIRST message on a
            # new connection; otherwise it closes the session ("server.version
            # must be first msg") and rejects every subsequent call. Send the
            # handshake inline here — not via call(), which would re-enter
            # connect() through _ensure_connected() and deadlock on _lock.
            self._id += 1
            handshake = json.dumps(
                {"id": self._id, "method": "server.version",
                 "params": ["nyc-explorer/1.0", "1.4"]}
            )
            assert self._writer and self._reader
            self._writer.write((handshake + "\n").encode())
            await self._writer.drain()
            hs_line = await asyncio.wait_for(self._reader.readline(), timeout=10.0)
            try:
                self._server_version = json.loads(hs_line).get("result")
            except Exception:
                self._server_version = None
        except Exception as exc:
            self._connected = False
            raise ElectrumXUnavailable(str(exc)) from exc

    async def _ensure_connected(self) -> None:
        if not self._connected or self._writer is None or self._writer.is_closing():
            await self.connect()

    async def call_many(self, calls: list[tuple[str, list]]) -> list[Any]:
        """Send requests together. Results are in order; a refused one is an ElectrumXError.

        ElectrumX may hold each request back for a second, so asking one by one adds up.
        """
        async with self._lock:
            await self._ensure_connected()
            ids = range(self._id + 1, self._id + 1 + len(calls))
            self._id += len(calls)
            lines = [json.dumps({"id": i, "method": m, "params": p}) + "\n" for i, (m, p) in zip(ids, calls)]
            replies: dict[int, dict] = {}
            try:
                assert self._writer and self._reader
                self._writer.write("".join(lines).encode())
                await self._writer.drain()
                async with asyncio.timeout(10.0):
                    while len(replies) < len(calls):
                        reply = json.loads(await self._reader.readline())
                        if reply.get("id") in ids:
                            replies[reply["id"]] = reply
            except BaseException as exc:
                # Also when cancelled: late replies must not reach the next caller.
                self._connected = False
                if self._writer:
                    self._writer.close()
                if isinstance(exc, Exception):
                    raise ElectrumXUnavailable(str(exc)) from exc
                raise
        return [ElectrumXError(r["error"]) if (r := replies[i]).get("error") else r["result"] for i in ids]

    async def call(self, method: str, params: list) -> Any:
        [result] = await self.call_many([(method, params)])
        if isinstance(result, ElectrumXError):
            raise result
        return result

    async def close(self) -> None:
        if self._writer:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except Exception:
                pass
        self._connected = False


# Singleton client re-used across requests
_client: ElectrumXClient | None = None
_client_lock = asyncio.Lock()


async def get_client() -> ElectrumXClient:
    global _client
    if _client is None:
        async with _client_lock:
            if _client is None:
                _client = ElectrumXClient()
    return _client


async def close_client() -> None:
    global _client
    if _client:
        await _client.close()
        _client = None


# ── Public API ───────────────────────────────────────────────────────────────

async def get_balance(address: str) -> dict:
    """Returns {"confirmed": <sat>, "unconfirmed": <sat>}."""
    client = await get_client()
    scripthash = address_to_scripthash(address)
    return await client.call("blockchain.scripthash.get_balance", [scripthash])


async def get_history(address: str) -> list[dict]:
    """Returns [{"tx_hash": ..., "height": ...}, ...]."""
    client = await get_client()
    scripthash = address_to_scripthash(address)
    return await client.call("blockchain.scripthash.get_history", [scripthash])


async def get_transaction(txid: str) -> str:
    """Returns raw hex transaction."""
    client = await get_client()
    return await client.call("blockchain.transaction.get", [txid])


async def get_server_info() -> dict:
    # server.version is sent once per connection during connect(); re-sending it
    # raises "server.version already sent". Ensure a connection (which performs
    # the handshake) via a harmless ping, then return the stored handshake result.
    client = await get_client()
    await client.call("server.ping", [])
    return {"server_version": client._server_version}


async def is_available() -> bool:
    try:
        client = await get_client()
        await client.call("server.ping", [])
        return True
    except ElectrumXUnavailable:
        return False
    except Exception:
        return False


async def get_address(address: str) -> list[Any]:
    """Balance, history and unspent outputs. Each may be an ElectrumXError instead."""
    client = await get_client()
    params = [address_to_scripthash(address)]
    return await client.call_many([
        ("blockchain.scripthash.get_balance", params),
        ("blockchain.scripthash.get_history", params),
        ("blockchain.scripthash.listunspent", params),
    ])
