from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import Field, field_validator

from src.schemas.common import AwareDatetime, FrozenSchemaModel


class BarTimeframe(StrEnum):
    MIN_1 = "1Min"
    MIN_5 = "5Min"
    MIN_15 = "15Min"
    HOUR_1 = "1Hour"
    DAY_1 = "1Day"


class MarketFeed(StrEnum):
    IEX = "iex"
    SIP = "sip"
    FINNHUB = "finnhub"
    MOCK = "mock"


def normalize_ticker(ticker: str) -> str:
    cleaned = ticker.strip().upper()
    if not cleaned:
        raise ValueError("ticker must be non-empty")
    return cleaned


def as_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


class Bar(FrozenSchemaModel):
    ticker: str = Field(min_length=1)
    timeframe: BarTimeframe
    ts: AwareDatetime
    open: Decimal = Field(gt=0)
    high: Decimal = Field(gt=0)
    low: Decimal = Field(gt=0)
    close: Decimal = Field(gt=0)
    volume: Decimal = Field(ge=0)
    vwap: Decimal | None = Field(default=None, gt=0)
    trade_count: int | None = Field(default=None, ge=0)
    source: str = Field(min_length=1)
    feed: MarketFeed
    as_of: AwareDatetime

    @field_validator("ticker")
    @classmethod
    def _ticker(cls, value: str) -> str:
        return normalize_ticker(value)


class Snapshot(FrozenSchemaModel):
    ticker: str = Field(min_length=1)
    price: Decimal = Field(gt=0)
    bid: Decimal | None = Field(default=None, gt=0)
    ask: Decimal | None = Field(default=None, gt=0)
    source: str = Field(min_length=1)
    feed: MarketFeed
    as_of: AwareDatetime

    @field_validator("ticker")
    @classmethod
    def _ticker(cls, value: str) -> str:
        return normalize_ticker(value)


class NewsItem(FrozenSchemaModel):
    ticker: str = Field(min_length=1)
    headline: str = Field(min_length=1)
    summary: str = ""
    publisher: str = Field(min_length=1)
    url: str = ""
    published_at: AwareDatetime
    source: str = Field(min_length=1)
    feed: MarketFeed
    as_of: AwareDatetime

    @field_validator("ticker")
    @classmethod
    def _ticker(cls, value: str) -> str:
        return normalize_ticker(value)


class EarningsEvent(FrozenSchemaModel):
    ticker: str = Field(min_length=1)
    report_date: date
    hour: str = ""
    eps_estimate: Decimal | None = None
    eps_actual: Decimal | None = None
    revenue_estimate: Decimal | None = None
    revenue_actual: Decimal | None = None
    source: str = Field(min_length=1)
    feed: MarketFeed
    as_of: AwareDatetime

    @field_validator("ticker")
    @classmethod
    def _ticker(cls, value: str) -> str:
        return normalize_ticker(value)
