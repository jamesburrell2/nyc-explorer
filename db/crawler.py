"""NYC P2P network crawler.

Implements a minimal Bitcoin-protocol handshake to discover and fingerprint
NewYorkCoin nodes. Like Bitnodes, it asks every node it reaches for more
addresses until no new ones turn up. Nodes behind a firewall accept no
connections, so those are only seen while they are connected to our own node.

  Magic bytes : 0xc0 c0 c0 c0  (NYC mainnet)
  Protocol    : 70012
  Default port: 17020
"""
import asyncio
import hashlib
import io
import ipaddress
import logging
import sqlite3
import struct
import time

from clients import rpc
from config import settings
from db.geo import locate

logger = logging.getLogger("nyc-crawler")

MAGIC           = b"\xc0\xc0\xc0\xc0"
PROTOCOL_VER    = 70012
SERVICES        = 0
DEFAULT_PORT    = 17020
MY_UA           = b"/nyc-explorer-crawler:2.0/"
CONNECT_TIMEOUT = 6.0
READ_TIMEOUT    = 12.0
MAX_CONCURRENT  = 20
CRAWL_INTERVAL  = 1800
PEER_INTERVAL   = 60          # firewalled nodes come and go, so look often
NODE_EXPIRY     = 86400 * 3
MAX_ADDR_AGE    = 86400 * 30
MAX_CANDIDATES  = 1000        # per crawl
MAX_ROUNDS      = 4


def _parse_seeds(raw):
    """Parse "ip,ip:port" from CRAWLER_SEEDS, skipping anything unusable."""
    seeds = []
    for item in filter(None, (part.strip() for part in raw.split(","))):
        ip, _, port = item.partition(":")  # IPv4 only
        if _is_routable(ip) and (not port or port.isdigit() and 0 < int(port) < 65536):
            seeds.append((ip, int(port) if port else DEFAULT_PORT))
        else:
            logger.warning("Ignoring an invalid entry in CRAWLER_SEEDS")
    return seeds


def _is_routable(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_global and not a.is_multicast


def is_nyc(subversion):
    """Dogecoin and others share NYC's network magic, so check the client name."""
    return "newyorkcoin" in subversion.lower()


def _clean(subversion):
    """Peers choose this text freely: keep it short and printable."""
    return "".join(c for c in subversion if c.isascii() and c.isprintable())[:80]


def _checksum(payload):
    return hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]

def _build_msg(command, payload=b""):
    cmd = command.encode().ljust(12, b"\x00")
    return MAGIC + cmd + struct.pack("<I", len(payload)) + _checksum(payload) + payload

def _varint(n):
    if n < 0xFD: return struct.pack("B", n)
    if n <= 0xFFFF: return b"\xfd" + struct.pack("<H", n)
    if n <= 0xFFFFFFFF: return b"\xfe" + struct.pack("<I", n)
    return b"\xff" + struct.pack("<Q", n)

def _varstr(s):
    return _varint(len(s)) + s

def _net_addr(ip="0.0.0.0", port=0, services=0):
    try:
        packed = ipaddress.IPv4Address(ip).packed
    except ValueError:
        packed = b"\x00" * 4
    return struct.pack("<Q", services) + b"\x00"*10 + b"\xff\xff" + packed + struct.pack(">H", port)

def _build_version(their_ip="0.0.0.0", their_port=DEFAULT_PORT):
    p  = struct.pack("<i", PROTOCOL_VER)
    p += struct.pack("<Q", SERVICES)
    p += struct.pack("<q", int(time.time()))
    p += _net_addr(their_ip, their_port, 0)
    p += _net_addr("0.0.0.0", 0, SERVICES)
    p += struct.pack("<Q", 0)
    p += _varstr(MY_UA)
    p += struct.pack("<i", 0)
    return _build_msg("version", p)

async def _read_msg(reader, timeout):
    hdr = await asyncio.wait_for(reader.readexactly(24), timeout=timeout)
    if hdr[:4] != MAGIC:
        raise ValueError(f"bad magic {hdr[:4].hex()}")
    cmd = hdr[4:16].rstrip(b"\x00").decode(errors="replace")
    n   = struct.unpack("<I", hdr[16:20])[0]
    if n > 4*1024*1024:
        raise ValueError("payload too large")
    payload = await asyncio.wait_for(reader.readexactly(n), timeout=timeout)
    return cmd, payload

def _parse_addr(payload):
    """Parse an ADDR message into (number of entries, usable nodes).

    Only nodes on the standard NYC port are kept: the others are ephemeral ports
    of firewalled nodes, or nodes of other coins that share NYC's network magic.
    """
    buf = io.BytesIO(payload)
    b = buf.read(1)
    if not b: return 0, []
    n = b[0]
    if n == 0xFD: n = struct.unpack("<H", buf.read(2))[0]
    elif n > 0xFD: return 0, []
    out = []
    oldest = time.time() - MAX_ADDR_AGE
    for _ in range(min(n, 1000)):
        entry = buf.read(30)
        if len(entry) < 30: break
        seen = struct.unpack("<I", entry[:4])[0]
        port = struct.unpack(">H", entry[28:])[0]
        a = ipaddress.IPv6Address(entry[12:28])
        ip = str(a.ipv4_mapped or a)
        if port == DEFAULT_PORT and seen > oldest and _is_routable(ip):
            out.append((ip, port))
    return n, out

async def _crawl_node(ip, port):
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, port), timeout=CONNECT_TIMEOUT)
    except Exception:
        return None

    info = {"ip": ip, "port": port, "subversion": "", "protocol": 0,
            "height": 0, "services": 0, "addrs": []}
    try:
        writer.write(_build_version(their_ip=ip, their_port=port))
        await writer.drain()
        got_verack = False
        deadline   = time.monotonic() + READ_TIMEOUT
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0: break
            try:
                cmd, payload = await _read_msg(reader, timeout=rem)
            except Exception:
                break
            if cmd == "version":
                buf = io.BytesIO(payload)
                info["protocol"]   = struct.unpack("<i", buf.read(4))[0]
                info["services"]   = struct.unpack("<Q", buf.read(8))[0]
                buf.read(8); buf.read(26); buf.read(26); buf.read(8)
                ua_b = buf.read(1)
                if ua_b:
                    ua_len = ua_b[0]
                    if ua_len == 0xFD: ua_len = struct.unpack("<H", buf.read(2))[0]
                    info["subversion"] = _clean(buf.read(ua_len).decode(errors="replace"))
                    if not is_nyc(info["subversion"]):
                        return None
                hb = buf.read(4)
                if len(hb) == 4:
                    info["height"] = struct.unpack("<i", hb)[0]
                writer.write(_build_msg("verack"))
                await writer.drain()
            elif cmd == "verack":
                got_verack = True
                writer.write(_build_msg("getaddr"))
                await writer.drain()
                deadline = time.monotonic() + READ_TIMEOUT
            elif cmd == "addr" and got_verack:
                # Nodes announce their own address first; keep reading until the
                # real answer arrives, which holds more than one entry.
                count, nodes = _parse_addr(payload)
                info["addrs"] += nodes
                if count > 1:
                    break
            elif cmd == "ping":
                writer.write(_build_msg("pong", payload))
                await writer.drain()
    except Exception as exc:
        logger.debug("crawl %s:%d: %s", ip, port, exc)
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass
    return info if info["subversion"] else None

def _upsert_node(db, info, listening):
    """Store a node seen just now. listening is None when we can't tell."""
    db.execute("""
        INSERT INTO crawled_nodes
            (ip,port,subversion,protocol,height,services,last_seen,reachable,listening)
        VALUES (?,?,?,?,?,?,?,1,?)
        ON CONFLICT(ip,port) DO UPDATE SET
            subversion=excluded.subversion, protocol=excluded.protocol,
            height=MAX(height, excluded.height), services=excluded.services,
            last_seen=excluded.last_seen, reachable=1,
            listening=COALESCE(?, listening)
    """, (info["ip"], info["port"], info["subversion"], info["protocol"], info["height"],
          info["services"], int(time.time()), int(bool(listening)), listening))


def peer_info(p):
    """Turn a getpeerinfo entry into a node, or None if it isn't an NYC node."""
    ip = p.get("addr", "").rpartition(":")[0].strip("[]")
    subversion = _clean(p.get("subver", ""))
    if not _is_routable(ip) or not is_nyc(subversion):
        return None
    try:
        services = int(p.get("services", "0"), 16)
    except (TypeError, ValueError):
        services = 0
    # Inbound peers connect from a random port, so store the standard one.
    return {"ip": ip, "port": DEFAULT_PORT, "subversion": subversion,
            "protocol": p.get("version", 0), "services": services,
            "height": max(p.get("startingheight", 0), p.get("synced_blocks", 0))}


async def _record_peers(db):
    peers = [(peer_info(p), p.get("inbound", True)) for p in await rpc.getpeerinfo()]
    online = {info["ip"] for info, _ in peers if info}
    with db:
        for info, inbound in peers:
            if info:
                _upsert_node(db, info, None if inbound else 1)
        # Firewalled nodes are only online while connected to us.
        for (ip,) in db.execute("SELECT ip FROM crawled_nodes WHERE reachable=1 AND listening=0").fetchall():
            if ip not in online:
                db.execute("UPDATE crawled_nodes SET reachable=0 WHERE ip=?", (ip,))
    return online


async def _starting_nodes(db):
    nodes = _parse_seeds(settings.CRAWLER_SEEDS)
    nodes += [tuple(r) for r in db.execute("SELECT ip,port FROM crawled_nodes")]
    oldest = time.time() - MAX_ADDR_AGE
    try:
        for a in await rpc.call("getnodeaddresses", 0):
            if a["port"] == DEFAULT_PORT and a["time"] > oldest and _is_routable(a["address"]):
                nodes.append((a["address"], a["port"]))
    except rpc.RPCError as exc:
        logger.warning("getnodeaddresses failed: %s", exc)
    return list(dict.fromkeys(nodes))


async def crawl(db):
    """Visit every known address, and the ones those nodes tell us about."""
    sem = asyncio.Semaphore(MAX_CONCURRENT)

    async def visit(ip, port):
        async with sem:
            return ip, port, await _crawl_node(ip, port)

    todo, visited, found = await _starting_nodes(db), set(), 0
    for _ in range(MAX_ROUNDS):
        todo = [n for n in todo if n not in visited][:MAX_CANDIDATES - len(visited)]
        if not todo:
            break
        visited.update(todo)
        results = await asyncio.gather(*(visit(*n) for n in todo))
        todo = []
        with db:
            for ip, port, info in results:
                if info:
                    found += 1
                    _upsert_node(db, info, 1)
                    todo += info["addrs"]
                else:
                    db.execute("UPDATE crawled_nodes SET listening=0, reachable=0 WHERE ip=? AND port=?", (ip, port))
        todo = list(dict.fromkeys(todo))
    logger.info("Crawl done: %d addresses tried, %d accept connections", len(visited), found)


async def run_crawler():
    """Background task. Runs only in the worker that holds the leader lock."""
    db = connect(settings.DB_PATH)
    last_crawl = None
    try:
        while True:
            try:
                if last_crawl is None or time.monotonic() - last_crawl > CRAWL_INTERVAL:
                    last_crawl = time.monotonic()
                    await _record_peers(db)  # so the crawl tries them too
                    await crawl(db)
                # After the crawl, so that connected nodes that refuse a second
                # connection still count as online.
                await _record_peers(db)
                with db:
                    db.execute("DELETE FROM crawled_nodes WHERE last_seen<?", (int(time.time()) - NODE_EXPIRY,))
                await locate(db, [r[0] for r in db.execute("SELECT ip FROM crawled_nodes")])
            except Exception:
                logger.exception("Crawler failed, trying again")
            await asyncio.sleep(PEER_INTERVAL)
    finally:
        db.close()


def connect(path):
    db = sqlite3.connect(path, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return db


SCHEMA = """
CREATE TABLE IF NOT EXISTS crawled_nodes (
    ip          TEXT NOT NULL,
    port        INTEGER NOT NULL DEFAULT 17020,
    subversion  TEXT    NOT NULL DEFAULT '',
    protocol    INTEGER NOT NULL DEFAULT 0,
    height      INTEGER NOT NULL DEFAULT 0,
    services    INTEGER NOT NULL DEFAULT 0,
    last_seen   INTEGER NOT NULL DEFAULT 0,
    reachable   INTEGER NOT NULL DEFAULT 0,   -- online at the last check
    listening   INTEGER NOT NULL DEFAULT 0,   -- accepts connections
    PRIMARY KEY (ip, port)
);
CREATE TABLE IF NOT EXISTS geo_cache (
    ip TEXT PRIMARY KEY, lat REAL, lon REAL, city TEXT, country TEXT, isp TEXT,
    fetched_at INTEGER NOT NULL
);
"""
