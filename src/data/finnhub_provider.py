from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import httpx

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

FINNHUB_BASE_URL = "https://finnhub.io/api/v1"


class FinnhubMarketDataProvider:
    """Finnhub free adapter: company news and earnings dates."""

    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.Client | None = None,
        now_fn=utc_now,
    ) -> None:
        self._api_key = api_key
        self._client = client or httpx.Client(base_url=FINNHUB_BASE_URL, timeout=10.0)
        self._owns_client = client is None
        self._now_fn = now_fn

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def get_bars(
        self,
        ticker: str,
        timeframe: BarTimeframe | str,
        start: datetime,
        end: datetime,
    ) -> list[Bar]:
        raise MarketDataError("Finnhub adapter does not serve OHLCV bars")

    def get_snapshot(self, ticker: str) -> Snapshot:
        raise MarketDataError("Finnhub adapter does not serve snapshots")

    def get_news(self, ticker: str, start: datetime, end: datetime) -> list[NewsItem]:
        symbol = normalize_ticker(ticker)
        _require_aware(start, end)
        payload = self._get(
            "/company-news",
            {
                "symbol": symbol,
                "from": start.astimezone(UTC).date().isoformat(),
                "to": end.astimezone(UTC).date().isoformat(),
            },
        )
        if not isinstance(payload, list):
            raise MarketDataVendorError(f"unexpected Finnhub news payload for {symbol}")
        as_of = self._now_fn()
        items: list[NewsItem] = []
        for row in payload:
            headline = str(row.get("headline") or "").strip()
            if not headline:
                continue
            published = datetime.fromtimestamp(int(row["datetime"]), tz=UTC)
            items.append(
                NewsItem(
                    ticker=symbol,
                    headline=headline,
                    summary=str(row.get("summary") or ""),
                    publisher=str(row.get("source") or "finnhub"),
                    url=str(row.get("url") or ""),
                    published_at=published,
                    source="finnhub",
                    feed=MarketFeed.FINNHUB,
                    as_of=as_of,
                )
            )
        return items

    def get_earnings(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
    ) -> list[EarningsEvent]:
        symbol = normalize_ticker(ticker)
        _require_aware(start, end)
        payload = self._get(
            "/calendar/earnings",
            {
                "symbol": symbol,
                "from": start.astimezone(UTC).date().isoformat(),
                "to": end.astimezone(UTC).date().isoformat(),
            },
        )
        rows = payload.get("earningsCalendar") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise MarketDataVendorError(f"unexpected Finnhub earnings payload for {symbol}")
        as_of = self._now_fn()
        events: list[EarningsEvent] = []
        for row in rows:
            report_date = datetime.fromisoformat(str(row["date"])).date()
            events.append(
                EarningsEvent(
                    ticker=str(row.get("symbol") or symbol),
                    report_date=report_date,
                    hour=str(row.get("hour") or ""),
                    eps_estimate=_optional_decimal(row.get("epsEstimate")),
                    eps_actual=_optional_decimal(row.get("epsActual")),
                    revenue_estimate=_optional_decimal(row.get("revenueEstimate")),
                    revenue_actual=_optional_decimal(row.get("revenueActual")),
                    source="finnhub",
                    feed=MarketFeed.FINNHUB,
                    as_of=as_of,
                )
            )
        return events

    def _get(self, path: str, params: dict[str, str]) -> object:
        try:
            response = self._client.get(
                path,
                params=params,
                headers={"X-Finnhub-Token": self._api_key},
            )
        except httpx.HTTPError as exc:
            raise MarketDataVendorError(f"Finnhub request failed for {path}") from exc
        if response.status_code == 429:
            raise MarketDataVendorError("Finnhub rate limit exceeded")
        if response.status_code >= 400:
            raise MarketDataVendorError(
                f"Finnhub request failed for {path}: HTTP {response.status_code}"
            )
        return response.json()


def _optional_decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    return as_decimal(value)


def _require_aware(*values: datetime) -> None:
    for value in values:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
