"""Async HTTP client for the nycd JSON-RPC interface."""
import asyncio
import base64
from typing import Any
from urllib.parse import urlparse, urlunparse
import aiohttp
from config import settings

_session: aiohttp.ClientSession | None = None
_lock = asyncio.Lock()

# The node queues 16 requests by default and refuses the rest, for Electrum and
# Rosetta too. With two workers, six each leaves them room.
MAX_CONNECTIONS = 6

# Parse credentials from RPC URL (http://user:pass@host:port/)
_parsed = urlparse(settings.RPC_URL)
_rpc_url = urlunparse(_parsed._replace(
    netloc=f"{_parsed.hostname}:{_parsed.port}" if _parsed.port else _parsed.hostname
))
_rpc_auth_header: dict = {}
if _parsed.username and _parsed.password:
    _token = base64.b64encode(f"{_parsed.username}:{_parsed.password}".encode()).decode()
    _rpc_auth_header = {"Authorization": f"Basic {_token}"}


async def get_session() -> aiohttp.ClientSession:
    global _session
    if _session is None or _session.closed:
        async with _lock:
            if _session is None or _session.closed:
                timeout = aiohttp.ClientTimeout(total=30)
                _session = aiohttp.ClientSession(
                    timeout=timeout, headers=_rpc_auth_header,
                    connector=aiohttp.TCPConnector(limit=MAX_CONNECTIONS))
    return _session


async def close_session() -> None:
    global _session
    if _session and not _session.closed:
        await _session.close()


class RPCError(Exception):
    def __init__(self, code: int, message: str):
        self.code = code
        self.message = message
        super().__init__(f"RPC error {code}: {message}")


async def _post(payload: Any) -> Any:
    session = await get_session()
    async with session.post(_rpc_url, json=payload) as resp:
        try:
            return await resp.json(content_type=None)
        except ValueError as e:  # plain text, e.g. "Work queue depth exceeded"
            raise RPCError(-1, f"nycd is not answering (HTTP {resp.status})") from e


async def call(method: str, *params: Any) -> Any:
    data = await _post({"jsonrpc": "1.0", "id": 1, "method": method, "params": list(params)})
    if not data:
        raise RPCError(-1, "Empty response from nycd")
    if data.get("error"):
        err = data["error"]
        raise RPCError(err.get("code", -1), err.get("message", "unknown"))
    return data["result"]


async def batch(calls: list[tuple[str, list]], skip_errors: bool = False) -> list[Any]:
    """Results in order. An item's error raises, or gives None with skip_errors."""
    payload = [
        {"jsonrpc": "1.0", "id": i, "method": m, "params": p}
        for i, (m, p) in enumerate(calls)
    ]
    data = await _post(payload)
    if not isinstance(data, list):
        raise RPCError(-1, "nycd did not accept the batch")
    data.sort(key=lambda x: x["id"])
    results = []
    for item in data:
        if item.get("error") and not skip_errors:
            err = item["error"]
            raise RPCError(err.get("code", -1), err.get("message", "unknown"))
        results.append(item["result"])
    return results


# ── Convenience wrappers ─────────────────────────────────────────────────────

async def getblockcount() -> int:
    return await call("getblockcount")


async def getblockhash(height: int) -> str:
    return await call("getblockhash", height)


async def getblock(hash_or_height: str | int, verbosity: int = 2) -> dict:
    if isinstance(hash_or_height, int):
        bh = await getblockhash(hash_or_height)
    else:
        bh = hash_or_height
    return await call("getblock", bh, verbosity)


async def getrawtransaction(txid: str, verbose: bool = True) -> dict:
    return await call("getrawtransaction", txid, 1 if verbose else 0)


async def getblockchaininfo() -> dict:
    return await call("getblockchaininfo")


async def getmininginfo() -> dict:
    return await call("getmininginfo")


async def getnetworkinfo() -> dict:
    return await call("getnetworkinfo")


async def getpeerinfo() -> list[dict]:
    return await call("getpeerinfo")


async def getmempoolinfo() -> dict:
    return await call("getmempoolinfo")


async def getrawmempool(verbose: bool = False) -> list | dict:
    return await call("getrawmempool", verbose)


async def gettxoutsetinfo() -> dict:
    return await call("gettxoutsetinfo")


async def scantxoutset(address: str) -> dict:
    """Scan UTXO set for a single address. Slow but works without ElectrumX."""
    return await call("scantxoutset", "start", [f"addr({address})"])


async def getlatest_blocks(count: int = 10) -> list[dict]:
    """Return the last `count` blocks with verbosity=1 (fast)."""
    tip = await getblockcount()
    heights = range(tip, max(tip - count, -1), -1)
    batch_calls = [("getblockhash", [h]) for h in heights]
    hashes = await batch(batch_calls)
    block_calls = [("getblock", [h, 1]) for h in hashes]
    return await batch(block_calls)
