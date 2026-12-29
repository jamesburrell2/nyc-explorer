"""Network stats page — peers, versions, hashrate/difficulty history, geo map."""
import asyncio
import re

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from clients import rpc
from db.database import get_db

router = APIRouter()
import time as _time

templates = Jinja2Templates(directory="templates")

def _ago(ts: int) -> str:
    diff = int(_time.time()) - int(ts)
    if diff < 60:    return f"{diff}s ago"
    if diff < 3600:  return f"{diff//60}m ago"
    if diff < 86400: return f"{diff//3600}h ago"
    return f"{diff//86400}d ago"

templates.env.filters["ago"] = _ago
templates.env.filters["fmt_num"] = lambda n: f"{int(n):,}"

_IP_RE = re.compile(r"^(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})")


async def _geolocate(ips: list[str]) -> dict[str, dict]:
    """Batch geolocate IPv4 addresses via ip-api.com (free, no key, 45 req/min)."""
    if not ips:
        return {}
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.post(
                "http://ip-api.com/batch",
                params={"fields": "query,lat,lon,city,country,isp,status"},
                json=[{"query": ip} for ip in ips[:100]],
            )
            return {
                e["query"]: e
                for e in r.json()
                if e.get("status") == "success"
            }
    except Exception:
        return {}


@router.get("/network", response_class=HTMLResponse)
async def network(request: Request):
    db = await get_db()

    netinfo, mining, peers = await asyncio.gather(
        rpc.getnetworkinfo(),
        rpc.getmininginfo(),
        rpc.getpeerinfo(),
    )

    # Aggregate subversions from directly connected peers
    subver_counts: dict[str, int] = {}
    for peer in peers:
        sv = peer.get("subver", "???")
        subver_counts[sv] = subver_counts.get(sv, 0) + 1
    subver_list = sorted(subver_counts.items(), key=lambda x: -x[1])

    # ── Crawled nodes from DB ────────────────────────────────────────────────
    async with db.execute(
        """SELECT ip, port, subversion, protocol, height, last_seen
           FROM crawled_nodes WHERE reachable=1 ORDER BY last_seen DESC"""
    ) as cur:
        crawled_rows = await cur.fetchall()
    crawled_nodes = [dict(r) for r in crawled_rows]

    crawled_sv_counts: dict[str, int] = {}
    for n in crawled_nodes:
        sv = n.get("subversion") or "???"
        crawled_sv_counts[sv] = crawled_sv_counts.get(sv, 0) + 1
    crawled_subver_list = sorted(crawled_sv_counts.items(), key=lambda x: -x[1])

    # ── Geolocate ────────────────────────────────────────────────────────────
    peer_ips: list[str] = []
    for p in peers:
        m = _IP_RE.match(p.get("addr", ""))
        if m:
            peer_ips.append(m.group(1))

    crawled_ips = [n["ip"] for n in crawled_nodes]

    my_ip: str | None = None
    local_addrs = netinfo.get("localaddresses", [])
    if local_addrs:
        my_ip = local_addrs[0].get("address")

    all_ips = list(set(peer_ips + crawled_ips + ([my_ip] if my_ip else [])))
    geo = await _geolocate(all_ips)

    # Build map-ready direct peer list
    map_peers: list[dict] = []
    for p in peers:
        m = _IP_RE.match(p.get("addr", ""))
        if not m:
            continue
        ip = m.group(1)
        g = geo.get(ip, {})
        if g.get("lat") and g.get("lon"):
            map_peers.append({
                "ip": ip,
                "addr": p["addr"],
                "lat": g["lat"],
                "lon": g["lon"],
                "city": g.get("city", ""),
                "country": g.get("country", ""),
                "isp": g.get("isp", ""),
                "inbound": p.get("inbound", True),
                "subver": p.get("subver", "?"),
            })

    # Build map-ready crawled-node list (different marker in template)
    map_crawled: list[dict] = []
    for n in crawled_nodes:
        g = geo.get(n["ip"], {})
        if g.get("lat") and g.get("lon"):
            map_crawled.append({
                "ip": n["ip"],
                "port": n["port"],
                "lat": g["lat"],
                "lon": g["lon"],
                "city": g.get("city", ""),
                "country": g.get("country", ""),
                "isp": g.get("isp", ""),
                "subver": n.get("subversion", "?"),
                "height": n.get("height", 0),
            })

    my_geo = geo.get(my_ip, {}) if my_ip else {}

    # Last 144 blocks of difficulty/hashrate history
    async with db.execute(
        """SELECT height, time, difficulty, hashrate
           FROM difficulty_history
           ORDER BY height DESC LIMIT 144"""
    ) as cur:
        rows = await cur.fetchall()
    diff_history = [dict(r) for r in reversed(rows)]

    return templates.TemplateResponse(
        "network.html",
        {
            "request": request,
            "netinfo": netinfo,
            "mining": mining,
            "peers": peers,
            "subver_list": subver_list,
            "diff_history": diff_history,
            "map_peers": map_peers,
            "my_geo": my_geo,
            "my_ip": my_ip,
            "crawled_nodes": crawled_nodes,
            "crawled_subver_list": crawled_subver_list,
            "map_crawled": map_crawled,
        },
    )
