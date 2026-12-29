"""Node locations from ip-api.com, looked up once per address and then cached."""
import logging
import time

import httpx

logger = logging.getLogger("geo")

CACHE_SECONDS = 86400 * 30
RETRY_SECONDS = 86400
BATCH = 100
FIELDS = "query,lat,lon,city,country,isp,status"


async def locate(db, ips) -> None:
    """Fill geo_cache for the addresses that are missing or out of date."""
    now = int(time.time())
    fresh = {r[0] for r in db.execute(
        "SELECT ip FROM geo_cache WHERE fetched_at > CASE WHEN lat IS NULL THEN ? ELSE ? END",
        (now - RETRY_SECONDS, now - CACHE_SECONDS))}
    missing = sorted(set(ips) - fresh)[:BATCH]
    if not missing:
        return
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            # The free service has no HTTPS. Only public node addresses are sent.
            reply = await client.post("http://ip-api.com/batch", params={"fields": FIELDS}, json=missing)
            reply.raise_for_status()
            entries = reply.json()
        rows = [(e["query"], *_position(e), *(str(e.get(k, ""))[:80] for k in ("city", "country", "isp")), now)
                for e in entries if e.get("query") in missing]
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError) as exc:
        logger.warning("Location lookup failed: %s", type(exc).__name__)
        return
    with db:
        db.executemany("INSERT OR REPLACE INTO geo_cache VALUES (?,?,?,?,?,?,?)", rows)


def _position(entry):
    if entry.get("status") != "success":
        return None, None
    lat, lon = float(entry["lat"]), float(entry["lon"])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("location out of range")
    return lat, lon
