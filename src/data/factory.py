from src.data.alpaca_provider import AlpacaMarketDataProvider
from src.data.cache import CachedMarketDataProvider, MarketDataCache
from src.data.composite import CompositeMarketDataProvider
from src.data.config import MarketDataSettings, load_market_data_settings
from src.data.finnhub_provider import FinnhubMarketDataProvider
from src.data.mock_provider import MockMarketDataProvider


def build_cached_provider(
    inner: object,
    settings: MarketDataSettings | None = None,
    *,
    cache: MarketDataCache | None = None,
) -> CachedMarketDataProvider:
    resolved = settings or load_market_data_settings()
    market_cache = cache or MarketDataCache(resolved.cache_dir, resolved.owner_id)
    return CachedMarketDataProvider(inner, market_cache)


def live_market_data_from_env(
    environ: dict[str, str] | None = None,
) -> CachedMarketDataProvider:
    settings = load_market_data_settings(environ)
    inner = CompositeMarketDataProvider(
        AlpacaMarketDataProvider(settings.alpaca_api_key, settings.alpaca_api_secret),
        FinnhubMarketDataProvider(settings.finnhub_api_key),
    )
    return build_cached_provider(inner, settings)


def mock_market_data(
    provider: MockMarketDataProvider | None = None,
    *,
    cache_dir: str,
    owner_id: str = "local-operator",
) -> CachedMarketDataProvider:
    inner = provider or MockMarketDataProvider()
    return CachedMarketDataProvider(inner, MarketDataCache(cache_dir, owner_id))
