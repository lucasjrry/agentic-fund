from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from src.data.errors import MarketDataConfigError
from src.schemas.common import V1_OWNER_ID

DEFAULT_CACHE_DIR = Path("data/market")


@dataclass(frozen=True)
class MarketDataSettings:
    alpaca_api_key: str
    alpaca_api_secret: str
    finnhub_api_key: str
    cache_dir: Path
    owner_id: str = V1_OWNER_ID


def load_market_data_settings(
    environ: dict[str, str] | None = None,
) -> MarketDataSettings:
    env = environ if environ is not None else os.environ
    alpaca_key = env.get("ALPACA_API_KEY", "").strip()
    alpaca_secret = env.get("ALPACA_API_SECRET", "").strip()
    finnhub_key = env.get("FINNHUB_API_KEY", "").strip()
    missing = [
        name
        for name, value in (
            ("ALPACA_API_KEY", alpaca_key),
            ("ALPACA_API_SECRET", alpaca_secret),
            ("FINNHUB_API_KEY", finnhub_key),
        )
        if not value
    ]
    if missing:
        raise MarketDataConfigError(
            "missing market-data credentials: " + ", ".join(missing)
        )
    cache_dir = Path(env.get("MARKET_DATA_CACHE_DIR", str(DEFAULT_CACHE_DIR)))
    owner_id = env.get("MARKET_DATA_OWNER_ID", V1_OWNER_ID).strip() or V1_OWNER_ID
    return MarketDataSettings(
        alpaca_api_key=alpaca_key,
        alpaca_api_secret=alpaca_secret,
        finnhub_api_key=finnhub_key,
        cache_dir=cache_dir,
        owner_id=owner_id,
    )
