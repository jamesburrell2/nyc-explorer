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
import struct
from base64 import b64decode
from typing import Any

from config import settings

# ── Base58 / scripthash helpers ──────────────────────────────────────────────

_B58_ALPHABET = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _b58decode(s: str) -> bytes:
    n = 0
    for char in s.encode():
        n = n * 58 + _B58_ALPHABET.index(char)
    result = n.to_bytes(25, "big")
    payload, checksum = result[:-4], result[-4:]
    h = hashlib.sha256(hashlib.sha256(payload).digest()).digest()
    if h[:4] != checksum:
        raise ValueError("Bad base58check checksum")
    return payload  # version_byte(1) + hash160(20)


def address_to_scripthash(address: str) -> str:
    """Convert a NYC base58check address to an ElectrumX scripthash hex."""
    payload = _b58decode(address)
    version = payload[0]
    hash160 = payload[1:21]

    if version in (60, 48, 0):  # P2PKH: NYC=60, LTC=48, BTC=0
        script = bytes([0x76, 0xa9, 0x14]) + hash160 + bytes([0x88, 0xac])
    elif version in (22, 5, 50):  # P2SH: NYC=22, BTC=5, LTC=50
        script = bytes([0xa9, 0x14]) + hash160 + bytes([0x87])
    else:
        raise ValueError(f"Unsupported address version byte: {version}")

    digest = hashlib.sha256(script).digest()
    return digest[::-1].hex()  # ElectrumX uses reversed SHA256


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

    async def call(self, method: str, params: list) -> Any:
        async with self._lock:
            await self._ensure_connected()
            self._id += 1
            request = json.dumps({"id": self._id, "method": method, "params": params})
            try:
                assert self._writer and self._reader
                self._writer.write((request + "\n").encode())
                await self._writer.drain()
                line = await asyncio.wait_for(self._reader.readline(), timeout=10.0)
                response = json.loads(line)
            except Exception as exc:
                self._connected = False
                if self._writer:
                    self._writer.close()
                raise ElectrumXUnavailable(str(exc)) from exc

            if response.get("error"):
                raise ElectrumXError(response["error"])
            return response["result"]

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


async def get_unspent(address: str) -> list[dict]:
    """Returns [{"tx_hash": ..., "tx_pos": ..., "value": ..., "height": ...}, ...]."""
    client = await get_client()
    scripthash = address_to_scripthash(address)
    return await client.call("blockchain.scripthash.listunspent", [scripthash])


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
