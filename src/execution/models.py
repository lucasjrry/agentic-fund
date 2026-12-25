from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from src.data.models import normalize_ticker
from src.schemas.common import SchemaModel
from src.schemas.tickets import TradeSide


class OrderType(StrEnum):
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"


class TimeInForce(StrEnum):
    DAY = "day"
    GTC = "gtc"


class BrokerOrderStatus(StrEnum):
    NEW = "new"
    ACCEPTED = "accepted"
    PENDING = "pending"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELED = "canceled"
    REJECTED = "rejected"
    REPLACED = "replaced"
    HELD = "held"
    EXPIRED = "expired"


OPEN_ORDER_STATUSES = frozenset(
    {
        BrokerOrderStatus.NEW,
        BrokerOrderStatus.ACCEPTED,
        BrokerOrderStatus.PENDING,
        BrokerOrderStatus.PARTIALLY_FILLED,
        BrokerOrderStatus.HELD,
    }
)


class OrderRequest(SchemaModel):
    """Normalized paper-order request. Agents never construct broker payloads."""

    account_id: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    fund_id: UUID
    client_order_id: str = Field(min_length=1, max_length=48)
    ticker: str = Field(min_length=1)
    side: TradeSide
    quantity: Decimal = Field(gt=0)
    order_type: OrderType = OrderType.LIMIT
    limit_price: Decimal | None = Field(default=None, gt=0)
    stop_price: Decimal | None = Field(default=None, gt=0)
    stop_loss: Decimal | None = Field(default=None, gt=0)
    take_profit: Decimal | None = Field(default=None, gt=0)
    time_in_force: TimeInForce = TimeInForce.DAY

    @field_validator("ticker")
    @classmethod
    def uppercase_ticker(cls, value: str) -> str:
        return normalize_ticker(value)

    @field_validator("client_order_id")
    @classmethod
    def strip_client_order_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("client_order_id must be non-empty")
        return cleaned

    @model_validator(mode="after")
    def validate_prices(self) -> "OrderRequest":
        if self.order_type == OrderType.LIMIT and self.limit_price is None:
            raise ValueError("limit orders require limit_price")
        if self.order_type == OrderType.STOP and self.stop_price is None:
            raise ValueError("stop orders require stop_price")
        if (self.stop_loss is None) != (self.take_profit is None):
            raise ValueError("bracket orders require both stop_loss and take_profit")
        if self.stop_loss is not None and self.order_type == OrderType.STOP:
            raise ValueError("stop orders cannot also carry a bracket")
        return self

    @property
    def is_bracket(self) -> bool:
        return self.stop_loss is not None and self.take_profit is not None


class BrokerOrder(SchemaModel):
    """Paper-broker order state returned to later execution callers."""

    order_id: str = Field(min_length=1)
    client_order_id: str = Field(min_length=1)
    account_id: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    fund_id: UUID | None = None
    ticker: str = Field(min_length=1)
    side: TradeSide
    quantity: Decimal = Field(gt=0)
    filled_quantity: Decimal = Field(default=Decimal("0"), ge=0)
    filled_avg_price: Decimal | None = Field(default=None, gt=0)
    status: BrokerOrderStatus
    order_type: OrderType
    limit_price: Decimal | None = Field(default=None, gt=0)
    stop_price: Decimal | None = Field(default=None, gt=0)
    stop_loss: Decimal | None = Field(default=None, gt=0)
    take_profit: Decimal | None = Field(default=None, gt=0)
    legs: list["BrokerOrder"] = Field(default_factory=list)

    @field_validator("ticker")
    @classmethod
    def uppercase_ticker(cls, value: str) -> str:
        return normalize_ticker(value)

    @property
    def remaining_quantity(self) -> Decimal:
        remaining = self.quantity - self.filled_quantity
        return remaining if remaining > 0 else Decimal("0")

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_ORDER_STATUSES and self.remaining_quantity > 0


def as_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))
