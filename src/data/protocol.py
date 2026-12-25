from datetime import datetime
from typing import Protocol

from src.data.models import Bar, BarTimeframe, EarningsEvent, NewsItem, Snapshot


class MarketDataProvider(Protocol):
    """Swappable market-data contract used by desks and later mark helpers."""

    def get_bars(
        self,
        ticker: str,
        timeframe: BarTimeframe | str,
        start: datetime,
        end: datetime,
    ) -> list[Bar]: ...

    def get_snapshot(self, ticker: str) -> Snapshot: ...

    def get_news(self, ticker: str, start: datetime, end: datetime) -> list[NewsItem]: ...

    def get_earnings(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
    ) -> list[EarningsEvent]: ...
