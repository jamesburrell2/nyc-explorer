"""Network page — nodes, client versions, map and hashrate."""
import asyncio
import time

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from clients import rpc
from db.database import get_db
from pages import templates

router = APIRouter()

SHOW_SECONDS = 86400  # a node counts as known for a day after it was last seen


async def known_nodes() -> list[dict]:
    db = await get_db()
    async with db.execute(
        """SELECT n.ip, n.port, n.subversion, n.protocol, n.height, n.last_seen,
                  n.reachable AS online, n.listening, g.lat, g.lon, g.city, g.country, g.isp
           FROM crawled_nodes n LEFT JOIN geo_cache g ON g.ip = n.ip
           WHERE n.last_seen > ? ORDER BY n.reachable DESC, n.last_seen DESC""",
        (int(time.time()) - SHOW_SECONDS,),
    ) as cur:
        return [dict(r) for r in await cur.fetchall()]


@router.get("/network", response_class=HTMLResponse)
async def network(request: Request):
    netinfo, mining, peers, nodes = await asyncio.gather(
        rpc.getnetworkinfo(), rpc.getmininginfo(), rpc.getpeerinfo(), known_nodes())

    versions: dict[str, int] = {}
    for n in nodes:
        versions[n["subversion"]] = versions.get(n["subversion"], 0) + 1

    directions = {p.get("addr", "").rpartition(":")[0].strip("[]"): "in" if p.get("inbound") else "out"
                  for p in peers}
    fields = ("ip", "port", "lat", "lon", "city", "country", "isp", "subversion", "height", "online", "listening")
    map_nodes = [{**{k: n[k] for k in fields}, "peer": directions.get(n["ip"])}
                 for n in nodes if n["lat"] is not None]

    db = await get_db()
    async with db.execute(
        "SELECT height, hashrate FROM difficulty_history ORDER BY height DESC LIMIT 144") as cur:
        history = [dict(r) for r in reversed(await cur.fetchall())]

    return templates.TemplateResponse(request, "network.html", {
        "netinfo": netinfo,
        "mining": mining,
        "peers": peers,
        "nodes": nodes,
        "online": sum(n["online"] for n in nodes),
        "versions": sorted(versions.items(), key=lambda x: -x[1]),
        "map_nodes": map_nodes,
        "diff_history": history,
    })
