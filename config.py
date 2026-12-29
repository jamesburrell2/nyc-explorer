from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # nycd RPC
    RPC_URL: str = "http://127.0.0.1:17021/"

    # ElectrumX
    ELECTRUMX_HOST: str = "127.0.0.1"
    ELECTRUMX_PORT: int = 50002
    ELECTRUMX_SSL: bool = True

    # SQLite database
    DB_PATH: str = "/var/lib/nyc-explorer/explorer.db"

    # Optional starting nodes for the crawler, as "ip,ip:port". Peers of the
    # connected node and nodes already in the database are always used.
    CRAWLER_SEEDS: str = ""

    # CoinGecko
    COINGECKO_COIN_ID: str = "newyorkcoin"

    # Total supply in full coins (for rich list % calc)
    NETWORK_TOTAL_SUPPLY: float = 144_036_000_000.0

    # App
    DEBUG: bool = False
    APP_HOST: str = "127.0.0.1"
    APP_PORT: int = 8005

    # Cache TTL (seconds)
    CACHE_TTL_BLOCKS: int = 30
    CACHE_TTL_NETWORK: int = 60
    CACHE_TTL_MARKETS: int = 300

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
