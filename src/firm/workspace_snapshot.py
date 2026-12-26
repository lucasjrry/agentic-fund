from decimal import Decimal
from uuid import UUID

from pydantic import Field, field_validator

from src.schemas.common import OwnerId, SchemaModel
from src.schemas.portfolio import Position
from src.schemas.tickets import LifecycleTicket, TradeSide, TradeTicket


def normalize_ticker(ticker: str) -> str:
    cleaned = ticker.strip().upper()
    if not cleaned:
        raise ValueError("ticker must be non-empty")
    return cleaned


class OpenOrder(SchemaModel):
    """Working broker order on the shared paper account."""

    owner_id: OwnerId
    ticker: str = Field(min_length=1)
    side: TradeSide
    quantity: Decimal = Field(gt=0)
    price: Decimal = Field(gt=0)
    fund_id: UUID | None = None
    order_id: str | None = None

    @field_validator("ticker")
    @classmethod
    def uppercase_ticker(cls, value: str) -> str:
        return normalize_ticker(value)


class AccountSnapshot(SchemaModel):
    """Caller-supplied shared paper-account state.

    S1-04 does not call a broker. Tests and later adapters fill this snapshot.
    """

    owner_id: OwnerId
    account_id: str = Field(min_length=1)
    cash: Decimal = Field(ge=0)
    buying_power: Decimal = Field(ge=0)
    open_orders: list[OpenOrder]


class WorkspaceSnapshot(SchemaModel):
    """Cross-fund activity and account state for a workspace risk check."""

    owner_id: OwnerId
    account: AccountSnapshot
    trade_tickets: list[TradeTicket] = Field(default_factory=list)
    lifecycle_tickets: list[LifecycleTicket] = Field(default_factory=list)
    positions: list[Position] = Field(default_factory=list)
    marks: dict[str, Decimal] = Field(default_factory=dict)

    @field_validator("marks")
    @classmethod
    def normalize_marks(cls, value: dict[str, Decimal]) -> dict[str, Decimal]:
        normalized: dict[str, Decimal] = {}
        for ticker, price in value.items():
            if price <= 0:
                raise ValueError("marks must be positive")
            normalized[normalize_ticker(ticker)] = price
        return normalized
