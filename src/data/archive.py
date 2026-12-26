from __future__ import annotations

import hashlib
import threading
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
from pydantic import TypeAdapter

from src.data.errors import MarketDataCacheError
from src.data.models import Bar, BarTimeframe, EarningsEvent, NewsItem, normalize_ticker

_BAR_LIST = TypeAdapter(list[Bar])
_NEWS_LIST = TypeAdapter(list[NewsItem])
_EARNINGS_LIST = TypeAdapter(list[EarningsEvent])


class MarketDataArchive:
    """Owner-scoped append-only history for daily bars, news, and earnings."""

    def __init__(self, archive_dir: str | Path, owner_id: str) -> None:
        self.archive_dir = Path(archive_dir)
        self.owner_id = owner_id
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        (self.archive_dir / "bars").mkdir(parents=True, exist_ok=True)
        self._db_path = self.archive_dir / "archive.duckdb"
        self._lock = threading.Lock()
        self._init_catalog()

    def merge_bars(self, bars: list[Bar]) -> None:
        daily = [bar for bar in bars if bar.timeframe == BarTimeframe.DAY_1]
        if not daily:
            return
        grouped: dict[str, list[Bar]] = {}
        for bar in daily:
            grouped.setdefault(bar.ticker, []).append(bar)
        with self._lock:
            for ticker, incoming in grouped.items():
                existing = self._load_bars_unlocked(ticker)
                merged = _merge_bars(existing, incoming)
                self._write_bars_unlocked(ticker, merged)

    def merge_news(self, items: list[NewsItem]) -> None:
        if not items:
            return
        with self._lock:
            con = self._connect()
            try:
                for item in items:
                    con.execute(
                        """
                        INSERT OR REPLACE INTO archive_news
                        (owner_id, news_key, ticker, published_at, payload)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        [
                            self.owner_id,
                            news_key(item),
                            item.ticker,
                            item.published_at,
                            item.model_dump_json(),
                        ],
                    )
            except Exception as exc:
                raise MarketDataCacheError(f"failed to write news archive: {exc}") from exc
            finally:
                con.close()

    def merge_earnings(self, events: list[EarningsEvent]) -> None:
        if not events:
            return
        with self._lock:
            con = self._connect()
            try:
                for event in events:
                    con.execute(
                        """
                        INSERT OR REPLACE INTO archive_earnings
                        (owner_id, ticker, report_date, payload)
                        VALUES (?, ?, ?, ?)
                        """,
                        [
                            self.owner_id,
                            event.ticker,
                            event.report_date.isoformat(),
                            event.model_dump_json(),
                        ],
                    )
            except Exception as exc:
                raise MarketDataCacheError(f"failed to write earnings archive: {exc}") from exc
            finally:
                con.close()

    def read_bars(
        self,
        ticker: str,
        start: datetime,
        end: datetime,
        timeframe: BarTimeframe | str = BarTimeframe.DAY_1,
    ) -> list[Bar]:
        tf = BarTimeframe(timeframe)
        if tf != BarTimeframe.DAY_1:
            return []
        symbol = normalize_ticker(ticker)
        with self._lock:
            bars = self._load_bars_unlocked(symbol)
        return [bar for bar in bars if start <= bar.ts <= end]

    def read_news(self, ticker: str, start: datetime, end: datetime) -> list[NewsItem]:
        symbol = normalize_ticker(ticker)
        con = self._connect()
        try:
            rows = con.execute(
                """
                SELECT payload FROM archive_news
                WHERE owner_id = ? AND ticker = ? AND published_at >= ? AND published_at <= ?
                ORDER BY published_at, news_key
                """,
                [self.owner_id, symbol, start, end],
            ).fetchall()
        except Exception as exc:
            raise MarketDataCacheError(f"failed to read news archive: {exc}") from exc
        finally:
            con.close()
        if not rows:
            return []
        return _NEWS_LIST.validate_json("[" + ",".join(row[0] for row in rows) + "]")

    def read_earnings(self, ticker: str, start: datetime, end: datetime) -> list[EarningsEvent]:
        symbol = normalize_ticker(ticker)
        start_date = start.astimezone(UTC).date()
        end_date = end.astimezone(UTC).date()
        con = self._connect()
        try:
            rows = con.execute(
                """
                SELECT payload FROM archive_earnings
                WHERE owner_id = ? AND ticker = ? AND report_date >= ? AND report_date <= ?
                ORDER BY report_date
                """,
                [self.owner_id, symbol, start_date.isoformat(), end_date.isoformat()],
            ).fetchall()
        except Exception as exc:
            raise MarketDataCacheError(f"failed to read earnings archive: {exc}") from exc
        finally:
            con.close()
        if not rows:
            return []
        return _EARNINGS_LIST.validate_json("[" + ",".join(row[0] for row in rows) + "]")

    def bar_count(self, ticker: str) -> int:
        with self._lock:
            return len(self._load_bars_unlocked(normalize_ticker(ticker)))

    def _init_catalog(self) -> None:
        con = self._connect()
        try:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS archive_bar_files (
                    owner_id VARCHAR NOT NULL,
                    ticker VARCHAR NOT NULL,
                    timeframe VARCHAR NOT NULL,
                    parquet_path VARCHAR NOT NULL,
                    PRIMARY KEY (owner_id, ticker, timeframe)
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS archive_news (
                    owner_id VARCHAR NOT NULL,
                    news_key VARCHAR NOT NULL,
                    ticker VARCHAR NOT NULL,
                    published_at TIMESTAMPTZ NOT NULL,
                    payload VARCHAR NOT NULL,
                    PRIMARY KEY (owner_id, news_key)
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS archive_earnings (
                    owner_id VARCHAR NOT NULL,
                    ticker VARCHAR NOT NULL,
                    report_date VARCHAR NOT NULL,
                    payload VARCHAR NOT NULL,
                    PRIMARY KEY (owner_id, ticker, report_date)
                )
                """
            )
        finally:
            con.close()

    def _load_bars_unlocked(self, ticker: str) -> list[Bar]:
        path = self._bar_path(ticker)
        if not path.exists():
            return []
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM read_parquet(?)", [str(path)]).fetchall()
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
            bars = _BAR_LIST.validate_python(payload)
            return sorted(bars, key=lambda bar: bar.ts)
        except Exception as exc:
            raise MarketDataCacheError(f"failed to read bar archive: {exc}") from exc
        finally:
            con.close()

    def _write_bars_unlocked(self, ticker: str, bars: list[Bar]) -> None:
        path = self._bar_path(ticker)
        records = [bar.model_dump(mode="json") for bar in bars]
        con = self._connect()
        try:
            con.execute("DROP TABLE IF EXISTS archive_bars_write")
            con.execute(
                """
                CREATE TABLE archive_bars_write (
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
                    INSERT INTO archive_bars_write VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            con.execute(f"COPY archive_bars_write TO '{path}' (FORMAT PARQUET)")
            con.execute(
                """
                INSERT OR REPLACE INTO archive_bar_files
                (owner_id, ticker, timeframe, parquet_path)
                VALUES (?, ?, ?, ?)
                """,
                [self.owner_id, ticker, BarTimeframe.DAY_1.value, str(path)],
            )
        except Exception as exc:
            raise MarketDataCacheError(f"failed to write bar archive: {exc}") from exc
        finally:
            con.close()

    def _bar_path(self, ticker: str) -> Path:
        digest = hashlib.sha256(f"{self.owner_id}|{ticker}|1Day".encode()).hexdigest()
        return self.archive_dir / "bars" / f"{digest}.parquet"

    def _connect(self) -> duckdb.DuckDBPyConnection:
        return duckdb.connect(str(self._db_path))


def news_key(item: NewsItem) -> str:
    url = item.url.strip()
    if url:
        return f"{item.ticker}|{url}"
    return f"{item.ticker}|{item.headline}|{item.published_at.astimezone(UTC).isoformat()}"


def merge_bar_window(
    live: list[Bar],
    archived: list[Bar],
    start: datetime,
    end: datetime,
) -> list[Bar]:
    return [bar for bar in _merge_bars(archived, live) if start <= bar.ts <= end]


def merge_news_window(
    live: list[NewsItem],
    archived: list[NewsItem],
    start: datetime,
    end: datetime,
) -> list[NewsItem]:
    merged: dict[str, NewsItem] = {news_key(item): item for item in archived}
    for item in live:
        merged[news_key(item)] = item
    return [
        item
        for item in sorted(merged.values(), key=lambda row: (row.published_at, news_key(row)))
        if start <= item.published_at <= end
    ]


def merge_earnings_window(
    live: list[EarningsEvent],
    archived: list[EarningsEvent],
    start: datetime,
    end: datetime,
) -> list[EarningsEvent]:
    start_date = start.astimezone(UTC).date()
    end_date = end.astimezone(UTC).date()
    merged: dict[date, EarningsEvent] = {event.report_date: event for event in archived}
    for event in live:
        merged[event.report_date] = event
    return [
        event
        for event in sorted(merged.values(), key=lambda row: row.report_date)
        if start_date <= event.report_date <= end_date
    ]


def _merge_bars(existing: list[Bar], incoming: list[Bar]) -> list[Bar]:
    merged = {bar.ts: bar for bar in existing}
    for bar in incoming:
        merged[bar.ts] = bar
    return sorted(merged.values(), key=lambda bar: bar.ts)
