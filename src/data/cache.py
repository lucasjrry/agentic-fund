from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TypeVar

import duckdb
from pydantic import TypeAdapter

from src.data.archive import (
    MarketDataArchive,
    merge_bar_window,
    merge_earnings_window,
    merge_news_window,
)
from src.data.errors import MarketDataCacheError
from src.data.models import Bar, BarTimeframe, EarningsEvent, NewsItem, Snapshot
from src.schemas.common import utc_now

T = TypeVar("T")

SNAPSHOT_TTL = timedelta(seconds=60)
INTRADAY_BAR_TTL = timedelta(minutes=5)
DAILY_BAR_TTL = timedelta(hours=12)
NEWS_TTL = timedelta(minutes=15)
EARNINGS_TTL = timedelta(hours=6)

_BAR_LIST = TypeAdapter(list[Bar])
_NEWS_LIST = TypeAdapter(list[NewsItem])
_EARNINGS_LIST = TypeAdapter(list[EarningsEvent])


def bars_ttl(timeframe: BarTimeframe) -> timedelta:
    if timeframe == BarTimeframe.DAY_1:
        return DAILY_BAR_TTL
    return INTRADAY_BAR_TTL


class MarketDataCache:
    """Owner-scoped DuckDB catalog with Parquet bar payloads."""

    def __init__(self, cache_dir: str | Path, owner_id: str) -> None:
        self.cache_dir = Path(cache_dir)
        self.owner_id = owner_id
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "bars").mkdir(parents=True, exist_ok=True)
        self._db_path = self.cache_dir / "catalog.duckdb"
        self._lock = threading.Lock()
        self._init_catalog()

    def close(self) -> None:
        return None

    def get_fresh(self, cache_key: str, ttl: timedelta, now: datetime) -> dict | None:
        row = self._fetch_row(cache_key)
        if row is None:
            return None
        fetched_at = _as_utc(row[0])
        if now - fetched_at > ttl:
            return None
        return {"fetched_at": fetched_at, "parquet_path": row[1], "payload": row[2]}

    def put_payload(self, cache_key: str, kind: str, payload: object, fetched_at: datetime) -> None:
        encoded = json.dumps(payload)
        with self._lock:
            con = self._connect()
            try:
                con.execute(
                    """
                    INSERT OR REPLACE INTO cache_catalog
                    (cache_key, owner_id, kind, fetched_at, parquet_path, payload)
                    VALUES (?, ?, ?, ?, NULL, ?)
                    """,
                    [cache_key, self.owner_id, kind, fetched_at, encoded],
                )
            except Exception as exc:  # pragma: no cover - duckdb errors wrapped
                raise MarketDataCacheError(f"failed to write cache payload: {exc}") from exc
            finally:
                con.close()

    def put_bars(self, cache_key: str, bars: list[Bar], fetched_at: datetime) -> None:
        parquet_path = self.cache_dir / "bars" / f"{_hash_key(cache_key)}.parquet"
        records = [bar.model_dump(mode="json") for bar in bars]
        with self._lock:
            con = self._connect()
            try:
                con.execute("DROP TABLE IF EXISTS bars_write")
                con.execute(
                    """
                    CREATE TABLE bars_write (
                        ticker VARCHAR,
                        timeframe VARCHAR,
                        ts VARCHAR,
                        open VARCHAR,
                        high VARCHAR,
                        low VARCHAR,
                        close VARCHAR,
                        volume VARCHAR,
                        vwap VARCHAR,
                        trade_count INTEGER,
                        source VARCHAR,
                        feed VARCHAR,
                        as_of VARCHAR
                    )
                    """
                )
                if records:
                    con.executemany(
                        """
                        INSERT INTO bars_write VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                row["ticker"],
                                row["timeframe"],
                                row["ts"],
                                row["open"],
                                row["high"],
                                row["low"],
                                row["close"],
                                row["volume"],
                                row["vwap"],
                                row["trade_count"],
                                row["source"],
                                row["feed"],
                                row["as_of"],
                            )
                            for row in records
                        ],
                    )
                con.execute(f"COPY bars_write TO '{parquet_path}' (FORMAT PARQUET)")
                con.execute(
                    """
                    INSERT OR REPLACE INTO cache_catalog
                    (cache_key, owner_id, kind, fetched_at, parquet_path, payload)
                    VALUES (?, ?, 'bars', ?, ?, NULL)
                    """,
                    [cache_key, self.owner_id, fetched_at, str(parquet_path)],
                )
            except Exception as exc:
                raise MarketDataCacheError(f"failed to write bar cache: {exc}") from exc
            finally:
                con.close()

    def load_bars(self, parquet_path: str) -> list[Bar]:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT * FROM read_parquet(?)",
                [parquet_path],
            ).fetchall()
            columns = [
                "ticker",
                "timeframe",
                "ts",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "vwap",
                "trade_count",
                "source",
                "feed",
                "as_of",
            ]
            payload = [dict(zip(columns, row, strict=True)) for row in rows]
            return _BAR_LIST.validate_python(payload)
        except Exception as exc:
            raise MarketDataCacheError(f"failed to read bar cache: {exc}") from exc
        finally:
            con.close()

    def load_snapshot(self, payload: str) -> Snapshot:
        return Snapshot.model_validate_json(payload)

    def load_news(self, payload: str) -> list[NewsItem]:
        return _NEWS_LIST.validate_json(payload)

    def load_earnings(self, payload: str) -> list[EarningsEvent]:
        return _EARNINGS_LIST.validate_json(payload)

    def _init_catalog(self) -> None:
        con = self._connect()
        try:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS cache_catalog (
                    cache_key VARCHAR PRIMARY KEY,
                    owner_id VARCHAR NOT NULL,
                    kind VARCHAR NOT NULL,
                    fetched_at TIMESTAMPTZ NOT NULL,
                    parquet_path VARCHAR,
                    payload VARCHAR
                )
                """
            )
        finally:
            con.close()

    def _fetch_row(self, cache_key: str) -> tuple | None:
        con = self._connect()
        try:
            result = con.execute(
                """
                SELECT fetched_at, parquet_path, payload
                FROM cache_catalog
                WHERE cache_key = ? AND owner_id = ?
                """,
                [cache_key, self.owner_id],
            ).fetchone()
            return result
        finally:
            con.close()

    def _connect(self) -> duckdb.DuckDBPyConnection:
        return duckdb.connect(str(self._db_path))


class CachedMarketDataProvider:
    """Caches another provider and coalesces concurrent misses for the same key."""

    def __init__(
        self,
        inner: object,
        cache: MarketDataCache,
        *,
        archive: MarketDataArchive | None = None,
        now_fn: Callable[[], datetime] = utc_now,
    ) -> None:
        self._inner = inner
        self._cache = cache
        self._archive = archive
        self._now_fn = now_fn
        self._locks_guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self.vendor_calls = 0

    def get_bars(
        self,
        ticker: str,
        timeframe: BarTimeframe | str,
        start: datetime,
        end: datetime,
    ) -> list[Bar]:
        tf = BarTimeframe(timeframe)
        key = _cache_key(
            "bars",
            self._cache.owner_id,
            ticker.strip().upper(),
            tf.value,
            _iso(start),
            _iso(end),
        )

        def fetch() -> list[Bar]:
            return self._inner.get_bars(ticker, tf, start, end)

        def load(entry: dict) -> list[Bar]:
            return self._cache.load_bars(entry["parquet_path"])

        def store(value: list[Bar], fetched_at: datetime) -> None:
            self._cache.put_bars(key, value, fetched_at)

        bars = self._get_or_fetch(key, bars_ttl(tf), fetch, load, store)
        if self._archive is None or tf != BarTimeframe.DAY_1:
            return bars
        self._archive.merge_bars(bars)
        archived = self._archive.read_bars(ticker, start, end, tf)
        return merge_bar_window(bars, archived, start, end)

    def get_snapshot(self, ticker: str) -> Snapshot:
        key = _cache_key("snapshot", self._cache.owner_id, ticker.strip().upper())

        def fetch() -> Snapshot:
            return self._inner.get_snapshot(ticker)

        def load(entry: dict) -> Snapshot:
            return self._cache.load_snapshot(entry["payload"])

        def store(value: Snapshot, fetched_at: datetime) -> None:
            self._cache.put_payload(key, "snapshot", value.model_dump(mode="json"), fetched_at)

        return self._get_or_fetch(key, SNAPSHOT_TTL, fetch, load, store)

    def get_news(self, ticker: str, start: datetime, end: datetime) -> list[NewsItem]:
        key = _cache_key(
            "news",
            self._cache.owner_id,
            ticker.strip().upper(),
            _iso(start),
            _iso(end),
        )

        def fetch() -> list[NewsItem]:
            return self._inner.get_news(ticker, start, end)

        def load(entry: dict) -> list[NewsItem]:
            return self._cache.load_news(entry["payload"])

        def store(value: list[NewsItem], fetched_at: datetime) -> None:
            payload = [item.model_dump(mode="json") for item in value]
            self._cache.put_payload(key, "news", payload, fetched_at)

        news = self._get_or_fetch(key, NEWS_TTL, fetch, load, store)
        if self._archive is None:
            return news
        self._archive.merge_news(news)
        archived = self._archive.read_news(ticker, start, end)
        return merge_news_window(news, archived, start, end)

    def get_earnings(self, ticker: str, start: datetime, end: datetime) -> list[EarningsEvent]:
        key = _cache_key(
            "earnings",
            self._cache.owner_id,
            ticker.strip().upper(),
            _iso(start),
            _iso(end),
        )

        def fetch() -> list[EarningsEvent]:
            return self._inner.get_earnings(ticker, start, end)

        def load(entry: dict) -> list[EarningsEvent]:
            return self._cache.load_earnings(entry["payload"])

        def store(value: list[EarningsEvent], fetched_at: datetime) -> None:
            payload = [item.model_dump(mode="json") for item in value]
            self._cache.put_payload(key, "earnings", payload, fetched_at)

        earnings = self._get_or_fetch(key, EARNINGS_TTL, fetch, load, store)
        if self._archive is None:
            return earnings
        self._archive.merge_earnings(earnings)
        archived = self._archive.read_earnings(ticker, start, end)
        return merge_earnings_window(earnings, archived, start, end)

    def _get_or_fetch(
        self,
        cache_key: str,
        ttl: timedelta,
        fetch: Callable[[], T],
        load: Callable[[dict], T],
        store: Callable[[T, datetime], None],
    ) -> T:
        now = self._now_fn()
        hit = self._cache.get_fresh(cache_key, ttl, now)
        if hit is not None:
            return load(hit)

        lock = self._lock_for(cache_key)
        with lock:
            now = self._now_fn()
            hit = self._cache.get_fresh(cache_key, ttl, now)
            if hit is not None:
                return load(hit)
            value = fetch()
            self.vendor_calls += 1
            store(value, now)
            return value

    def _lock_for(self, cache_key: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(cache_key)
            if lock is None:
                lock = threading.Lock()
                self._locks[cache_key] = lock
            return lock


def snapshot_marks(provider: object, tickers: list[str]) -> dict[str, Decimal]:
    marks: dict[str, Decimal] = {}
    for ticker in tickers:
        snapshot = provider.get_snapshot(ticker)
        marks[snapshot.ticker] = snapshot.price
    return marks


def _cache_key(*parts: str) -> str:
    return "|".join(parts)


def _hash_key(cache_key: str) -> str:
    return hashlib.sha256(cache_key.encode("utf-8")).hexdigest()


def _iso(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC).isoformat()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
