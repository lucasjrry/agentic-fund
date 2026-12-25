class MarketDataError(Exception):
    """Base error for market-data configuration, cache, and vendor failures."""


class MarketDataConfigError(MarketDataError):
    """Raised when required market-data credentials or settings are missing."""


class MarketDataVendorError(MarketDataError):
    """Raised when Alpaca or Finnhub returns an unusable response."""


class MarketDataCacheError(MarketDataError):
    """Raised when the local DuckDB/Parquet cache cannot be read or written."""
