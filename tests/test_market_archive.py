from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from src.data.archive import MarketDataArchive
from src.data.cache import (
    DAILY_BAR_TTL,
    EARNINGS_TTL,
    NEWS_TTL,
    CachedMarketDataProvider,
    MarketDataCache,
)
from src.data.mock_provider import MockMarketDataProvider, sample_snapshot
from src.data.models import Bar, BarTimeframe, EarningsEvent, MarketFeed, NewsItem
from src.desks.facts import BAR_LOOKBACK, EARNINGS_LOOKBACK, NEWS_LOOKBACK


def _now() -> datetime:
    return datetime(2026, 12, 24, 18, 0, tzinfo=UTC)


def _bar(ts: datetime, close: str = "190.25", timeframe: BarTimeframe = BarTimeframe.DAY_1) -> Bar:
    price = Decimal(close)
    return Bar(
        ticker="AAPL",
        timeframe=timeframe,
        ts=ts,
        open=price,
        high=price,
        low=price,
        close=price,
        volume=Decimal("1000000"),
        source="mock",
        feed=MarketFeed.MOCK,
        as_of=_now(),
    )


def _news(published_at: datetime, headline: str, url: str) -> NewsItem:
    return NewsItem(
        ticker="AAPL",
        headline=headline,
        summary="Archived headline",
        publisher="Mock Wire",
        url=url,
        published_at=published_at,
        source="mock",
        feed=MarketFeed.MOCK,
        as_of=_now(),
    )


def _earnings(report_date: datetime, eps_actual: str | None = None) -> EarningsEvent:
    return EarningsEvent(
        ticker="AAPL",
        report_date=report_date.date(),
        hour="amc",
        eps_estimate=Decimal("2.10"),
        eps_actual=None if eps_actual is None else Decimal(eps_actual),
        source="mock",
        feed=MarketFeed.MOCK,
        as_of=_now(),
    )


def _cached(tmp_path, inner: MockMarketDataProvider, clock: dict, owner_id: str = "local-operator"):
    cache_dir = tmp_path / owner_id
    return CachedMarketDataProvider(
        inner,
        MarketDataCache(cache_dir, owner_id),
        archive=MarketDataArchive(cache_dir / "archive", owner_id),
        now_fn=lambda: clock["now"],
    )


def test_archive_survives_ttl_expiry(tmp_path) -> None:
    old_bar = _bar(datetime(2026, 11, 1, 21, 0, tzinfo=UTC))
    old_news = _news(
        datetime(2026, 10, 1, 15, 0, tzinfo=UTC), "Old catalyst", "https://example.test/old"
    )
    old_earnings = _earnings(datetime(2026, 9, 15, tzinfo=UTC))
    inner = MockMarketDataProvider(
        bars={"AAPL": [old_bar]},
        snapshots={"AAPL": sample_snapshot()},
        news={"AAPL": [old_news]},
        earnings={"AAPL": [old_earnings]},
        now_fn=_now,
    )
    clock = {"now": _now()}
    cached = _cached(tmp_path, inner, clock)
    start = datetime(2026, 9, 1, tzinfo=UTC)
    end = datetime(2026, 12, 31, tzinfo=UTC)

    cached.get_bars("AAPL", BarTimeframe.DAY_1, start, end)
    cached.get_news("AAPL", start, end)
    cached.get_earnings("AAPL", start, end)

    inner._bars["AAPL"] = []
    inner._news["AAPL"] = []
    inner._earnings["AAPL"] = []
    clock["now"] = _now() + max(DAILY_BAR_TTL, NEWS_TTL, EARNINGS_TTL) + timedelta(seconds=1)

    bars = cached.get_bars("AAPL", BarTimeframe.DAY_1, start, end)
    news = cached.get_news("AAPL", start, end)
    earnings = cached.get_earnings("AAPL", start, end)

    assert [bar.ts for bar in bars] == [old_bar.ts]
    assert [item.headline for item in news] == ["Old catalyst"]
    assert [event.report_date for event in earnings] == [old_earnings.report_date]


def test_short_vendor_window_still_returns_archived_history(tmp_path) -> None:
    old_news = _news(
        datetime(2026, 10, 1, 15, 0, tzinfo=UTC), "Old catalyst", "https://example.test/old"
    )
    recent_news = _news(_now() - timedelta(days=2), "Fresh headline", "https://example.test/new")
    old_earnings = _earnings(datetime(2026, 9, 15, tzinfo=UTC))
    recent_earnings = _earnings(datetime(2026, 12, 20, tzinfo=UTC))
    inner = MockMarketDataProvider(
        news={"AAPL": [old_news, recent_news]},
        earnings={"AAPL": [old_earnings, recent_earnings]},
        now_fn=_now,
    )
    clock = {"now": _now()}
    cached = _cached(tmp_path, inner, clock)
    wide_start = datetime(2026, 9, 1, tzinfo=UTC)
    end = _now()

    cached.get_news("AAPL", wide_start, end)
    cached.get_earnings("AAPL", wide_start, end)

    inner._news["AAPL"] = [recent_news]
    inner._earnings["AAPL"] = [recent_earnings]
    clock["now"] = _now() + max(NEWS_TTL, EARNINGS_TTL) + timedelta(seconds=1)

    news = cached.get_news("AAPL", wide_start, end)
    earnings = cached.get_earnings("AAPL", wide_start, end)

    assert [item.headline for item in news] == ["Old catalyst", "Fresh headline"]
    assert [event.report_date for event in earnings] == [
        old_earnings.report_date,
        recent_earnings.report_date,
    ]


def test_refetch_merges_same_bar_timestamp(tmp_path) -> None:
    stamp = datetime(2026, 12, 23, 21, 0, tzinfo=UTC)
    inner = MockMarketDataProvider(bars={"AAPL": [_bar(stamp, "190.25")]}, now_fn=_now)
    clock = {"now": _now()}
    cached = _cached(tmp_path, inner, clock)
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = datetime(2026, 12, 31, tzinfo=UTC)

    cached.get_bars("AAPL", BarTimeframe.DAY_1, start, end)
    inner._bars["AAPL"] = [_bar(stamp, "191.00")]
    clock["now"] = _now() + DAILY_BAR_TTL + timedelta(seconds=1)
    bars = cached.get_bars("AAPL", BarTimeframe.DAY_1, start, end)
    archive = MarketDataArchive(tmp_path / "local-operator" / "archive", "local-operator")

    assert len(bars) == 1
    assert bars[0].close == Decimal("191.00")
    assert archive.bar_count("AAPL") == 1


def test_archive_reads_are_owner_scoped(tmp_path) -> None:
    bar = _bar(datetime(2026, 12, 23, 21, 0, tzinfo=UTC))
    news = _news(
        datetime(2026, 12, 20, 15, 0, tzinfo=UTC), "Owner headline", "https://example.test/owner"
    )
    earnings = _earnings(datetime(2026, 12, 18, tzinfo=UTC))
    archive_dir = tmp_path / "archive"
    first = MarketDataArchive(archive_dir, "owner-a")
    second = MarketDataArchive(archive_dir, "owner-b")
    first.merge_bars([bar])
    first.merge_news([news])
    first.merge_earnings([earnings])
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = datetime(2026, 12, 31, tzinfo=UTC)

    assert first.read_bars("AAPL", start, end)
    assert first.read_news("AAPL", start, end)
    assert first.read_earnings("AAPL", start, end)
    assert second.read_bars("AAPL", start, end) == []
    assert second.read_news("AAPL", start, end) == []
    assert second.read_earnings("AAPL", start, end) == []


def test_snapshots_and_intraday_bars_are_not_archived(tmp_path) -> None:
    intraday = _bar(datetime(2026, 12, 24, 17, 0, tzinfo=UTC), timeframe=BarTimeframe.MIN_1)
    inner = MockMarketDataProvider(
        bars={"AAPL": [intraday]},
        snapshots={"AAPL": sample_snapshot()},
        now_fn=_now,
    )
    clock = {"now": _now()}
    cached = _cached(tmp_path, inner, clock)
    start = datetime(2026, 12, 24, 16, 0, tzinfo=UTC)
    end = _now()

    cached.get_snapshot("AAPL")
    cached.get_bars("AAPL", BarTimeframe.MIN_1, start, end)
    archive = MarketDataArchive(tmp_path / "local-operator" / "archive", "local-operator")

    assert archive.bar_count("AAPL") == 0
    assert archive.read_news("AAPL", start, end) == []
    assert archive.read_earnings("AAPL", start, end) == []


def test_research_lookbacks_cover_archived_windows() -> None:
    assert BAR_LOOKBACK == timedelta(days=365)
    assert NEWS_LOOKBACK == timedelta(days=90)
    assert EARNINGS_LOOKBACK == timedelta(days=365)
