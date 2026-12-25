from __future__ import annotations

from datetime import datetime, timedelta
from typing import Protocol

from alpaca.data.enums import DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, StockSnapshotRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

from src.data.errors import MarketDataError, MarketDataVendorError
from src.data.models import (
    Bar,
    BarTimeframe,
    EarningsEvent,
    MarketFeed,
    NewsItem,
    Snapshot,
    as_decimal,
    normalize_ticker,
)
from src.schemas.common import utc_now

SIP_DELAY = timedelta(minutes=15)

_TIMEFRAMES: dict[BarTimeframe, TimeFrame] = {
    BarTimeframe.MIN_1: TimeFrame.Minute,
    BarTimeframe.MIN_5: TimeFrame(5, TimeFrameUnit.Minute),
    BarTimeframe.MIN_15: TimeFrame(15, TimeFrameUnit.Minute),
    BarTimeframe.HOUR_1: TimeFrame.Hour,
    BarTimeframe.DAY_1: TimeFrame.Day,
}


class AlpacaDataClient(Protocol):
    def get_stock_bars(self, request_params: StockBarsRequest) -> object: ...

    def get_stock_snapshot(self, request_params: StockSnapshotRequest) -> object: ...


def bars_feed_for_end(end: datetime, now: datetime) -> MarketFeed:
    """Use delayed SIP history when the window ends at least 15 minutes ago."""
    _require_aware(end, now)
    if end <= now - SIP_DELAY:
        return MarketFeed.SIP
    return MarketFeed.IEX


class AlpacaMarketDataProvider:
    """Alpaca Basic adapter: historical bars plus IEX snapshots."""

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        *,
        client: AlpacaDataClient | None = None,
        now_fn=utc_now,
    ) -> None:
        self._client = client or StockHistoricalDataClient(api_key, api_secret)
        self._now_fn = now_fn

    def get_bars(
        self,
        ticker: str,
        timeframe: BarTimeframe | str,
        start: datetime,
        end: datetime,
    ) -> list[Bar]:
        symbol = normalize_ticker(ticker)
        tf = BarTimeframe(timeframe)
        _require_aware(start, end)
        now = self._now_fn()
        feed = bars_feed_for_end(end, now)
        request = StockBarsRequest(
            symbol_or_symbols=symbol,
            timeframe=_TIMEFRAMES[tf],
            start=start,
            end=end,
            feed=DataFeed.SIP if feed == MarketFeed.SIP else DataFeed.IEX,
        )
        try:
            raw = self._client.get_stock_bars(request)
        except Exception as exc:
            raise MarketDataVendorError(f"Alpaca bars request failed for {symbol}") from exc
        rows = _extract_symbol_rows(raw, symbol)
        as_of = now
        return [
            Bar(
                ticker=symbol,
                timeframe=tf,
                ts=_attr(row, "timestamp"),
                open=as_decimal(_attr(row, "open")),
                high=as_decimal(_attr(row, "high")),
                low=as_decimal(_attr(row, "low")),
                close=as_decimal(_attr(row, "close")),
                volume=as_decimal(_attr(row, "volume")),
                vwap=_optional_decimal(_attr(row, "vwap", None)),
                trade_count=_attr(row, "trade_count", None),
                source="alpaca",
                feed=feed,
                as_of=as_of,
            )
            for row in rows
        ]

    def get_snapshot(self, ticker: str) -> Snapshot:
        symbol = normalize_ticker(ticker)
        request = StockSnapshotRequest(symbol_or_symbols=symbol, feed=DataFeed.IEX)
        try:
            raw = self._client.get_stock_snapshot(request)
        except Exception as exc:
            raise MarketDataVendorError(f"Alpaca snapshot request failed for {symbol}") from exc
        snapshot = _extract_symbol_value(raw, symbol)
        if snapshot is None:
            raise MarketDataVendorError(f"Alpaca returned no snapshot for {symbol}")
        trade = _attr(snapshot, "latest_trade", None)
        quote = _attr(snapshot, "latest_quote", None)
        daily = _attr(snapshot, "daily_bar", None)
        price = None
        as_of = self._now_fn()
        if trade is not None and _attr(trade, "price", None) is not None:
            price = as_decimal(_attr(trade, "price"))
            as_of = _attr(trade, "timestamp", as_of)
        elif daily is not None and _attr(daily, "close", None) is not None:
            price = as_decimal(_attr(daily, "close"))
            as_of = _attr(daily, "timestamp", as_of)
        if price is None:
            raise MarketDataVendorError(f"Alpaca snapshot for {symbol} has no usable price")
        bid = _optional_decimal(_attr(quote, "bid_price", None) if quote is not None else None)
        ask = _optional_decimal(_attr(quote, "ask_price", None) if quote is not None else None)
        return Snapshot(
            ticker=symbol,
            price=price,
            bid=bid,
            ask=ask,
            source="alpaca",
            feed=MarketFeed.IEX,
            as_of=as_of,
        )

    def get_news(self, ticker: str, start: datetime, end: datetime) -> list[NewsItem]:
        raise MarketDataError("Alpaca Basic adapter does not serve company news")

    def get_earnings(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
    ) -> list[EarningsEvent]:
        raise MarketDataError("Alpaca Basic adapter does not serve earnings dates")


def _extract_symbol_rows(raw: object, symbol: str) -> list[object]:
    data = raw.data if hasattr(raw, "data") else raw
    if isinstance(data, dict):
        rows = data.get(symbol, [])
        return list(rows)
    raise MarketDataVendorError(f"unexpected Alpaca bars payload for {symbol}")


def _extract_symbol_value(raw: object, symbol: str) -> object | None:
    if isinstance(raw, dict):
        return raw.get(symbol)
    data = getattr(raw, "data", None)
    if isinstance(data, dict):
        return data.get(symbol)
    return None


def _attr(obj: object, name: str, default: object = ...):
    if isinstance(obj, dict):
        if default is ...:
            return obj[name]
        return obj.get(name, default)
    if default is ...:
        return getattr(obj, name)
    return getattr(obj, name, default)


def _optional_decimal(value: object):
    if value is None:
        return None
    return as_decimal(value)


def _require_aware(*values: datetime) -> None:
    for value in values:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
