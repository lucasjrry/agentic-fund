from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from alpaca.data.enums import DataFeed
from src.data.alpaca_provider import AlpacaMarketDataProvider, bars_feed_for_end
from src.data.cache import (
    SNAPSHOT_TTL,
    CachedMarketDataProvider,
    MarketDataCache,
    snapshot_marks,
)
from src.data.composite import CompositeMarketDataProvider
from src.data.config import load_market_data_settings
from src.data.errors import MarketDataConfigError, MarketDataVendorError
from src.data.finnhub_provider import FinnhubMarketDataProvider
from src.data.mock_provider import MockMarketDataProvider, sample_snapshot
from src.data.models import (
    Bar,
    BarTimeframe,
    EarningsEvent,
    MarketFeed,
    NewsItem,
)


def _now() -> datetime:
    return datetime(2026, 12, 24, 18, 0, tzinfo=UTC)


def _bar(ts: datetime | None = None) -> Bar:
    stamp = ts or datetime(2026, 12, 23, 21, 0, tzinfo=UTC)
    return Bar(
        ticker="AAPL",
        timeframe=BarTimeframe.DAY_1,
        ts=stamp,
        open=Decimal("189.00"),
        high=Decimal("191.00"),
        low=Decimal("188.50"),
        close=Decimal("190.25"),
        volume=Decimal("1000000"),
        source="mock",
        feed=MarketFeed.MOCK,
        as_of=_now(),
    )


def _news() -> NewsItem:
    return NewsItem(
        ticker="AAPL",
        headline="Apple raises guidance",
        summary="Services growth accelerated.",
        publisher="Reuters",
        url="https://example.test/aapl",
        published_at=datetime(2026, 12, 23, 15, 0, tzinfo=UTC),
        source="mock",
        feed=MarketFeed.MOCK,
        as_of=_now(),
    )


def _earnings() -> EarningsEvent:
    return EarningsEvent(
        ticker="AAPL",
        report_date=datetime(2026, 12, 28, tzinfo=UTC).date(),
        hour="amc",
        eps_estimate=Decimal("2.10"),
        source="mock",
        feed=MarketFeed.MOCK,
        as_of=_now(),
    )


def _mock_provider() -> MockMarketDataProvider:
    return MockMarketDataProvider(
        bars={"AAPL": [_bar()]},
        snapshots={"AAPL": sample_snapshot()},
        news={"AAPL": [_news()]},
        earnings={"AAPL": [_earnings()]},
        now_fn=_now,
    )


def test_mock_provider_returns_typed_models() -> None:
    provider = _mock_provider()
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = datetime(2026, 12, 31, tzinfo=UTC)

    bars = provider.get_bars("aapl", BarTimeframe.DAY_1, start, end)
    snapshot = provider.get_snapshot("AAPL")
    news = provider.get_news("AAPL", start, end)
    earnings = provider.get_earnings("AAPL", start, end)

    assert bars[0].close == Decimal("190.25")
    assert snapshot.price == Decimal("190.25")
    assert news[0].headline.startswith("Apple")
    assert earnings[0].hour == "amc"


def test_cache_hit_skips_vendor(tmp_path) -> None:
    inner = _mock_provider()
    cached = CachedMarketDataProvider(
        inner,
        MarketDataCache(tmp_path / "cache", "local-operator"),
        now_fn=_now,
    )
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = datetime(2026, 12, 31, tzinfo=UTC)

    first = cached.get_bars("AAPL", "1Day", start, end)
    second = cached.get_bars("AAPL", "1Day", start, end)
    cached.get_snapshot("AAPL")
    cached.get_snapshot("AAPL")
    cached.get_news("AAPL", start, end)
    cached.get_news("AAPL", start, end)
    cached.get_earnings("AAPL", start, end)
    cached.get_earnings("AAPL", start, end)

    assert first == second
    assert inner.calls.count(("get_bars", "AAPL")) == 1
    assert inner.calls.count(("get_snapshot", "AAPL")) == 1
    assert inner.calls.count(("get_news", "AAPL")) == 1
    assert inner.calls.count(("get_earnings", "AAPL")) == 1


def test_stale_snapshot_refetches(tmp_path) -> None:
    inner = _mock_provider()
    clock = {"now": _now()}
    cached = CachedMarketDataProvider(
        inner,
        MarketDataCache(tmp_path / "cache", "local-operator"),
        now_fn=lambda: clock["now"],
    )

    cached.get_snapshot("AAPL")
    clock["now"] = _now() + SNAPSHOT_TTL + timedelta(seconds=1)
    cached.get_snapshot("AAPL")

    assert inner.calls.count(("get_snapshot", "AAPL")) == 2


def test_concurrent_snapshot_calls_share_one_fetch(tmp_path) -> None:
    class SlowProvider(MockMarketDataProvider):
        def get_snapshot(self, ticker: str):
            import time

            time.sleep(0.05)
            return super().get_snapshot(ticker)

    inner = SlowProvider(snapshots={"AAPL": sample_snapshot()}, now_fn=_now)
    cached = CachedMarketDataProvider(
        inner,
        MarketDataCache(tmp_path / "cache", "local-operator"),
        now_fn=_now,
    )

    import threading

    results: list[Decimal] = []

    def worker() -> None:
        results.append(cached.get_snapshot("AAPL").price)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results == [Decimal("190.25")] * 4
    assert inner.calls.count(("get_snapshot", "AAPL")) == 1


def test_bars_feed_uses_sip_when_end_is_delayed() -> None:
    now = _now()
    delayed_end = now - timedelta(minutes=15)
    recent_end = now - timedelta(minutes=5)

    assert bars_feed_for_end(delayed_end, now) == MarketFeed.SIP
    assert bars_feed_for_end(recent_end, now) == MarketFeed.IEX


def test_alpaca_maps_bars_and_snapshots_and_selects_feed() -> None:
    captured: dict[str, object] = {}

    class FakeClient:
        def get_stock_bars(self, request_params):
            captured["bars_feed"] = request_params.feed
            bar = SimpleNamespace(
                timestamp=datetime(2026, 12, 23, 21, 0, tzinfo=UTC),
                open=189.0,
                high=191.0,
                low=188.5,
                close=190.25,
                volume=1000,
                vwap=190.1,
                trade_count=12,
            )
            return SimpleNamespace(data={"AAPL": [bar]})

        def get_stock_snapshot(self, request_params):
            captured["snapshot_feed"] = request_params.feed
            return {
                "AAPL": SimpleNamespace(
                    latest_trade=SimpleNamespace(
                        price=190.25,
                        timestamp=datetime(2026, 12, 24, 17, 59, tzinfo=UTC),
                    ),
                    latest_quote=SimpleNamespace(bid_price=190.24, ask_price=190.26),
                    daily_bar=None,
                )
            }

    provider = AlpacaMarketDataProvider("key", "secret", client=FakeClient(), now_fn=_now)
    start = datetime(2026, 12, 1, tzinfo=UTC)
    delayed_end = _now() - timedelta(minutes=20)

    bars = provider.get_bars("AAPL", BarTimeframe.DAY_1, start, delayed_end)
    snapshot = provider.get_snapshot("AAPL")

    assert captured["bars_feed"] == DataFeed.SIP
    assert captured["snapshot_feed"] == DataFeed.IEX
    assert bars[0].feed == MarketFeed.SIP
    assert bars[0].close == Decimal("190.25")
    assert snapshot.price == Decimal("190.25")
    assert snapshot.feed == MarketFeed.IEX


def test_finnhub_maps_news_and_earnings() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/company-news"):
            return httpx.Response(
                200,
                json=[
                    {
                        "headline": "Apple raises guidance",
                        "summary": "Services growth accelerated.",
                        "source": "Reuters",
                        "url": "https://example.test/aapl",
                        "datetime": int(datetime(2026, 12, 23, 15, 0, tzinfo=UTC).timestamp()),
                    }
                ],
            )
        if request.url.path.endswith("/calendar/earnings"):
            return httpx.Response(
                200,
                json={
                    "earningsCalendar": [
                        {
                            "symbol": "AAPL",
                            "date": "2026-12-28",
                            "hour": "amc",
                            "epsEstimate": 2.1,
                            "epsActual": None,
                            "revenueEstimate": 120000000000,
                            "revenueActual": None,
                        }
                    ]
                },
            )
        return httpx.Response(404, json={"error": "missing"})

    client = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="https://finnhub.io/api/v1",
    )
    provider = FinnhubMarketDataProvider("token", client=client, now_fn=_now)
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = datetime(2026, 12, 31, tzinfo=UTC)

    news = provider.get_news("AAPL", start, end)
    earnings = provider.get_earnings("AAPL", start, end)

    assert news[0].publisher == "Reuters"
    assert earnings[0].eps_estimate == Decimal("2.1")
    assert earnings[0].report_date.isoformat() == "2026-12-28"


def test_missing_credentials_raise_config_error() -> None:
    with pytest.raises(MarketDataConfigError, match="ALPACA_API_KEY"):
        load_market_data_settings({})


def test_snapshot_marks_returns_decimal_prices() -> None:
    marks = snapshot_marks(_mock_provider(), ["AAPL"])
    assert marks == {"AAPL": Decimal("190.25")}


def test_composite_routes_news_to_finnhub() -> None:
    alpaca = AlpacaMarketDataProvider(
        "key",
        "secret",
        client=SimpleNamespace(
            get_stock_bars=lambda request_params: SimpleNamespace(data={"AAPL": []}),
            get_stock_snapshot=lambda request_params: {
                "AAPL": SimpleNamespace(
                    latest_trade=SimpleNamespace(price=190.25, timestamp=_now()),
                    latest_quote=None,
                    daily_bar=None,
                )
            },
        ),
        now_fn=_now,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    finnhub = FinnhubMarketDataProvider(
        "token",
        client=httpx.Client(
            transport=httpx.MockTransport(handler),
            base_url="https://finnhub.io/api/v1",
        ),
        now_fn=_now,
    )
    composite = CompositeMarketDataProvider(alpaca, finnhub)
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = datetime(2026, 12, 31, tzinfo=UTC)

    assert composite.get_snapshot("AAPL").source == "alpaca"
    assert composite.get_news("AAPL", start, end) == []


def test_missing_mock_snapshot_raises() -> None:
    with pytest.raises(MarketDataVendorError, match="MSFT"):
        MockMarketDataProvider().get_snapshot("MSFT")
