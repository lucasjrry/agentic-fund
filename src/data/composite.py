from datetime import datetime

from src.data.alpaca_provider import AlpacaMarketDataProvider
from src.data.finnhub_provider import FinnhubMarketDataProvider
from src.data.models import Bar, BarTimeframe, EarningsEvent, NewsItem, Snapshot


class CompositeMarketDataProvider:
    """Routes bars/snapshots to Alpaca and news/earnings to Finnhub."""

    def __init__(
        self,
        alpaca: AlpacaMarketDataProvider,
        finnhub: FinnhubMarketDataProvider,
    ) -> None:
        self._alpaca = alpaca
        self._finnhub = finnhub

    def get_bars(
        self,
        ticker: str,
        timeframe: BarTimeframe | str,
        start: datetime,
        end: datetime,
    ) -> list[Bar]:
        return self._alpaca.get_bars(ticker, timeframe, start, end)

    def get_snapshot(self, ticker: str) -> Snapshot:
        return self._alpaca.get_snapshot(ticker)

    def get_news(self, ticker: str, start: datetime, end: datetime) -> list[NewsItem]:
        return self._finnhub.get_news(ticker, start, end)

    def get_earnings(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
    ) -> list[EarningsEvent]:
        return self._finnhub.get_earnings(ticker, start, end)
