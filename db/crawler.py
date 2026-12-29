"""NYC P2P network crawler.

Implements a minimal Bitcoin-protocol handshake to discover and fingerprint
all reachable nodes on the NewYorkCoin mainnet.

  Magic bytes : 0xc0 c0 c0 c0  (NYC mainnet)
  Protocol    : 70012
  Default port: 17020
"""
import asyncio
import fcntl
import hashlib
import io
import ipaddress
import logging
import struct
import time

import aiosqlite

from clients import rpc
from config import settings
from db.database import get_db

logger = logging.getLogger("nyc-crawler")

MAGIC           = b"\xc0\xc0\xc0\xc0"
PROTOCOL_VER    = 70012
SERVICES        = 0
DEFAULT_PORT    = 17020
MY_UA           = b"/nyc-explorer-crawler:1.0/"
CONNECT_TIMEOUT = 6.0
READ_TIMEOUT    = 8.0
MAX_CONCURRENT  = 20
CRAWL_INTERVAL  = 1800
NODE_EXPIRY     = 86400 * 3


def _parse_seeds(raw):
    """Parse "ip,ip:port" from CRAWLER_SEEDS, skipping anything unusable."""
    seeds = []
    for item in filter(None, (part.strip() for part in raw.split(","))):
        ip, _, port = item.partition(":")
        if _is_routable(ip) and (not port or port.isdigit() and 0 < int(port) < 65536):
            seeds.append((ip, int(port) if port else DEFAULT_PORT))
        else:
            logger.warning("Ignoring an invalid entry in CRAWLER_SEEDS")
    return seeds


_PRIVATE = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("0.0.0.0/8"),
]

def _is_routable(ip):
    try:
        a = ipaddress.IPv4Address(ip)
        return not any(a in n for n in _PRIVATE)
    except ValueError:
        return False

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
    """Parse ADDR message; only return nodes advertising the standard P2P port.

    Nodes behind NAT advertise their ephemeral source port (e.g. 56865) in the
    ADDR payload rather than a real listen port.  Filtering to DEFAULT_PORT
    avoids storing thousands of unconnectable ephemeral-port entries.
    """
    buf = io.BytesIO(payload)
    b = buf.read(1)
    if not b: return []
    n = b[0]
    if n == 0xFD: n = struct.unpack("<H", buf.read(2))[0]
    elif n == 0xFE: n = struct.unpack("<I", buf.read(4))[0]
    elif n == 0xFF: n = struct.unpack("<Q", buf.read(8))[0]
    out = []
    for _ in range(min(n, 1000)):
        buf.read(4); buf.read(8)
        ipv6 = buf.read(16)
        pb = buf.read(2)
        if len(pb) < 2: break
        port = struct.unpack(">H", pb)[0]
        if ipv6[:12] == b"\x00"*10 + b"\xff\xff":
            ip = str(ipaddress.IPv4Address(ipv6[12:]))
            # Only accept nodes listening on the canonical NYC P2P port.
            if _is_routable(ip) and port == DEFAULT_PORT:
                out.append((ip, port))
    return out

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
                    info["subversion"] = buf.read(ua_len).decode(errors="replace")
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
                info["addrs"] = _parse_addr(payload)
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

async def _upsert_node(db, info):
    await db.execute("""
        INSERT INTO crawled_nodes
            (ip,port,subversion,protocol,height,services,last_seen,reachable)
        VALUES (?,?,?,?,?,?,?,1)
        ON CONFLICT(ip,port) DO UPDATE SET
            subversion=excluded.subversion, protocol=excluded.protocol,
            height=excluded.height, services=excluded.services,
            last_seen=excluded.last_seen, reachable=1
    """, (info["ip"], info["port"], info["subversion"],
          info["protocol"], info["height"], info["services"], int(time.time())))

async def _mark_unreachable(db, ip, port):
    await db.execute(
        "UPDATE crawled_nodes SET reachable=0 WHERE ip=? AND port=?", (ip, port))

async def _add_candidate(db, ip, port):
    await db.execute(
        "INSERT OR IGNORE INTO crawled_nodes"
        " (ip,port,subversion,protocol,height,services,last_seen,reachable)"
        " VALUES (?,?,?,0,0,0,0,0)",
        (ip, port, ""),
    )


async def _upsert_from_peerinfo(db):
    """Pull all connected peers from RPC and upsert into crawled_nodes.

    This captures inbound/NAT nodes that our outbound P2P crawler cannot reach
    directly; their subversion, height, and services are already known via RPC.
    Peers are always stored on the canonical port (DEFAULT_PORT=17020) since
    the ephemeral source port they connected from is not a listen address.
    """
    try:
        peers = await rpc.getpeerinfo()
    except Exception as exc:
        logger.warning("getpeerinfo failed: %s", exc)
        return 0

    count = 0
    for p in peers:
        addr = p.get("addr", "")
        parts = addr.rsplit(":", 1)
        if len(parts) != 2:
            continue
        try:
            pip = parts[0].strip("[]")
            if not _is_routable(pip):
                continue
            # RPC returns services as a hex string e.g. "000000000000040d"
            svc_raw = p.get("services", 0)
            svc = int(svc_raw, 16) if isinstance(svc_raw, str) else int(svc_raw)
            info = {
                "ip":         pip,
                "port":       DEFAULT_PORT,
                "subversion": p.get("subver", ""),
                "protocol":   p.get("version", 0),
                "height":     p.get("startingheight", 0),
                "services":   svc,
            }
            if info["subversion"]:
                await _upsert_node(db, info)
                count += 1
        except (ValueError, KeyError):
            pass
    return count


_CRAWLER_LOCK_FILE = "/tmp/nyc-explorer-crawler.lock"


async def run_crawler():
    """Background asyncio task: continuously crawl the NYC P2P network.

    Uses a file lock so that only one uvicorn worker runs the crawler when
    --workers > 1 is used.  The other worker(s) exit immediately.
    """
    # Elect the single crawler worker via a non-blocking exclusive file lock.
    try:
        _lock_fd = open(_CRAWLER_LOCK_FILE, "w")
        fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        logger.info("Crawler: another worker holds the lock; this worker will not crawl.")
        return

    logger.info("P2P crawler starting (warm-up 20s)")
    await asyncio.sleep(20)

    db = await get_db()
    for ip, port in _parse_seeds(settings.CRAWLER_SEEDS):
        await _add_candidate(db, ip, port)
    try:
        for p in await rpc.getpeerinfo():
            addr = p.get("addr", "")
            parts = addr.rsplit(":", 1)
            if len(parts) == 2:
                try:
                    pip = parts[0].strip("[]")
                    if _is_routable(pip):
                        await _add_candidate(db, pip, DEFAULT_PORT)
                except ValueError:
                    pass
    except Exception as exc:
        logger.warning("seed from RPC failed: %s", exc)
    await db.commit()

    sem = asyncio.Semaphore(MAX_CONCURRENT)

    async def _crawl_and_store(ip, port):
        async with sem:
            info = await _crawl_node(ip, port)
        if info:
            await _upsert_node(db, info)
            return info["addrs"]   # list -> reachable via outbound P2P
        await _mark_unreachable(db, ip, port)
        return None   # None -> not reachable outbound (fixes reachable counter)

    while True:
        try:
            # Phase 1: outbound P2P crawl of all known candidates.
            async with db.execute("SELECT ip,port FROM crawled_nodes") as cur:
                candidates = [(r[0], r[1]) for r in await cur.fetchall()]
            logger.info("Crawler: %d candidates for outbound crawl", len(candidates))
            known = set(candidates)

            results = await asyncio.gather(
                *[asyncio.create_task(_crawl_and_store(ip, port))
                  for ip, port in candidates],
                return_exceptions=True,
            )
            new_count = 0
            for res in results:
                if not isinstance(res, list):
                    continue
                for new_ip, new_port in res:
                    if (new_ip, new_port) not in known:
                        await _add_candidate(db, new_ip, new_port)
                        known.add((new_ip, new_port))
                        new_count += 1

            # Phase 2: upsert peers currently connected to our node via RPC.
            # This runs AFTER the outbound crawl so it has the final say on
            # reachable=1 — NAT/inbound nodes that we cannot crawl outbound
            # are correctly shown as active if they are currently connected.
            peer_count = await _upsert_from_peerinfo(db)
            if peer_count:
                logger.info("Crawler: upserted %d peers from getpeerinfo", peer_count)

            cutoff = int(time.time()) - NODE_EXPIRY
            await db.execute(
                "DELETE FROM crawled_nodes WHERE last_seen>0 AND last_seen<?", (cutoff,))
            await db.commit()
            reachable = sum(1 for r in results if isinstance(r, list))
            logger.info("Crawler done: %d/%d outbound-reachable, %d new",
                        reachable, len(candidates), new_count)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Crawler error: %s", exc)
        await asyncio.sleep(CRAWL_INTERVAL)
