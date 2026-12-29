"""Shared template setup and input helpers for the page routers."""
import hashlib
import time
from pathlib import Path

from fastapi.templating import Jinja2Templates

from db.chain import data_text, op_return_data

templates = Jinja2Templates(directory="templates")


def static_url(path: str) -> str:
    """A link that changes with the file, because browsers cache it for a week."""
    digest = hashlib.sha256((Path("static") / path).read_bytes()).hexdigest()[:10]
    return f"/static/{path}?v={digest}"


templates.env.globals["css_url"] = static_url("css/style.css")
templates.env.globals["js_url"] = static_url("js/explorer.js")


def _ago(ts) -> str:
    diff = max(0, int(time.time()) - int(ts))
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if diff >= size:
            return f"{diff // size}{unit} ago"
    return f"{diff}s ago"


def _op_return(script_hex: str) -> dict | None:
    data = op_return_data(bytes.fromhex(script_hex))
    return None if data is None else {"hex": data.hex(), "text": data_text(data), "size": len(data)}


templates.env.filters["ago"] = _ago
templates.env.filters["fmt_num"] = lambda n: f"{int(n):,}"
templates.env.filters["op_return"] = _op_return


def nyc(sat: int) -> str:
    """Exact amount in NYC, without going through a float."""
    sign, sat = "-" if sat < 0 else "", abs(sat)
    return f"{sign}{sat // 10 ** 8:,}.{sat % 10 ** 8:08d}"


templates.env.filters["nyc"] = nyc


def clamp(page: int, total_pages: int) -> int:
    return max(1, min(page, max(1, total_pages)))


def is_hash(value: str) -> bool:
    return len(value) == 64 and all(c in "0123456789abcdefABCDEF" for c in value)
