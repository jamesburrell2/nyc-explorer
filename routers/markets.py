"""Markets page — price data from CoinGecko."""
import asyncio
import time
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
import httpx

from config import settings

router = APIRouter()
templates = Jinja2Templates(directory="templates")

_cache: dict = {}
_cache_time: float = 0.0


async def _fetch_market_data() -> dict:
    global _cache, _cache_time
    now = time.time()
    if _cache and now - _cache_time < settings.CACHE_TTL_MARKETS:
        return _cache

    coin_id = settings.COINGECKO_COIN_ID
    async with httpx.AsyncClient(timeout=10.0) as client:
        price_resp, chart_resp = await asyncio.gather(
            client.get(
                f"https://api.coingecko.com/api/v3/coins/{coin_id}",
                params={"localization": "false", "tickers": "true",
                        "market_data": "true", "community_data": "false",
                        "developer_data": "false"},
            ),
            client.get(
                f"https://api.coingecko.com/api/v3/coins/{coin_id}/market_chart",
                params={"vs_currency": "usd", "days": "30"},
            ),
            return_exceptions=True,
        )

    data: dict = {"coin": None, "chart": None, "error": None}

    if isinstance(price_resp, Exception) or price_resp.status_code != 200:
        data["error"] = "CoinGecko unavailable or coin not listed"
    else:
        data["coin"] = price_resp.json()

    if not isinstance(chart_resp, Exception) and chart_resp.status_code == 200:
        raw = chart_resp.json()
        # Downsample to ~60 points for the chart
        prices = raw.get("prices", [])
        step = max(1, len(prices) // 60)
        data["chart"] = prices[::step]

    _cache = data
    _cache_time = now
    return data


@router.get("/markets", response_class=HTMLResponse)
async def markets(request: Request):
    data = await _fetch_market_data()
    return templates.TemplateResponse(
        "markets.html",
        {
            "request": request,
            "coin": data.get("coin"),
            "chart": data.get("chart") or [],
            "market_error": data.get("error"),
        },
    )
