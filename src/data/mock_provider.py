from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from src.data.errors import MarketDataVendorError
from src.data.models import (
    Bar,
    BarTimeframe,
    EarningsEvent,
    MarketFeed,
    NewsItem,
    Snapshot,
    normalize_ticker,
)
from src.schemas.common import utc_now


class MockMarketDataProvider:
    """Deterministic in-memory provider for tests and offline development."""

    def __init__(
        self,
        *,
        bars: dict[str, list[Bar]] | None = None,
        snapshots: dict[str, Snapshot] | None = None,
        news: dict[str, list[NewsItem]] | None = None,
        earnings: dict[str, list[EarningsEvent]] | None = None,
        now_fn=utc_now,
    ) -> None:
        self._bars = bars or {}
        self._snapshots = snapshots or {}
        self._news = news or {}
        self._earnings = earnings or {}
        self._now_fn = now_fn
        self.calls: list[tuple[str, str]] = []

    def get_bars(
        self,
        ticker: str,
        timeframe: BarTimeframe | str,
        start: datetime,
        end: datetime,
    ) -> list[Bar]:
        symbol = normalize_ticker(ticker)
        tf = BarTimeframe(timeframe)
        self.calls.append(("get_bars", symbol))
        _require_aware(start, end)
        rows = [
            bar
            for bar in self._bars.get(symbol, [])
            if bar.timeframe == tf and start <= bar.ts <= end
        ]
        return rows

    def get_snapshot(self, ticker: str) -> Snapshot:
        symbol = normalize_ticker(ticker)
        self.calls.append(("get_snapshot", symbol))
        snapshot = self._snapshots.get(symbol)
        if snapshot is None:
            raise MarketDataVendorError(f"no mock snapshot for {symbol}")
        return snapshot

    def get_news(self, ticker: str, start: datetime, end: datetime) -> list[NewsItem]:
        symbol = normalize_ticker(ticker)
        self.calls.append(("get_news", symbol))
        _require_aware(start, end)
        return [
            item
            for item in self._news.get(symbol, [])
            if start <= item.published_at <= end
        ]

    def get_earnings(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
    ) -> list[EarningsEvent]:
        symbol = normalize_ticker(ticker)
        self.calls.append(("get_earnings", symbol))
        _require_aware(start, end)
        start_date = start.astimezone(UTC).date()
        end_date = end.astimezone(UTC).date()
        return [
            event
            for event in self._earnings.get(symbol, [])
            if start_date <= event.report_date <= end_date
        ]


def sample_snapshot(ticker: str = "AAPL", price: str = "190.25") -> Snapshot:
    now = datetime(2026, 12, 24, 18, 0, tzinfo=UTC)
    return Snapshot(
        ticker=ticker,
        price=Decimal(price),
        bid=Decimal(price) - Decimal("0.01"),
        ask=Decimal(price) + Decimal("0.01"),
        source="mock",
        feed=MarketFeed.MOCK,
        as_of=now,
    )


def _require_aware(*values: datetime) -> None:
    for value in values:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
