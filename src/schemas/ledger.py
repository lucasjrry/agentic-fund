from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import Field, model_validator

from src.schemas.common import AwareDatetime, FrozenSchemaModel, OwnerId, new_id, utc_now
from src.schemas.tickets import TradeSide


class LedgerEventType(StrEnum):
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    FILL = "FILL"
    FEE = "FEE"
    DIVIDEND = "DIVIDEND"


class LedgerEvent(FrozenSchemaModel):
    event_id: UUID = Field(default_factory=new_id)
    fund_id: UUID
    owner_id: OwnerId
    event_type: LedgerEventType
    occurred_at: AwareDatetime = Field(default_factory=utc_now)
    cash_amount: Decimal
    ticker: str | None = None
    quantity: Decimal | None = Field(default=None, gt=0)
    price: Decimal | None = Field(default=None, gt=0)
    fee: Decimal | None = Field(default=None, ge=0)
    agent_id: UUID | None = None
    side: TradeSide | None = None
    idempotency_key: str | None = None

    @model_validator(mode="after")
    def validate_event_fields(self) -> "LedgerEvent":
        if self.event_type in {LedgerEventType.DEPOSIT, LedgerEventType.WITHDRAWAL}:
            if self.cash_amount <= 0:
                raise ValueError(f"{self.event_type} requires a positive cash_amount")
        if self.event_type == LedgerEventType.FILL:
            if (
                not self.ticker
                or self.quantity is None
                or self.price is None
                or self.agent_id is None
                or self.side is None
            ):
                raise ValueError("FILL requires ticker, quantity, price, agent_id, and side")
            notional = self.quantity * self.price
            expected_cash = -notional if self.side == TradeSide.BUY else notional
            if self.cash_amount != expected_cash:
                raise ValueError("FILL cash_amount must equal signed quantity * price")
        if self.event_type == LedgerEventType.FEE and self.cash_amount >= 0:
            raise ValueError("FEE requires a negative cash_amount")
        if self.event_type == LedgerEventType.DIVIDEND and self.cash_amount <= 0:
            raise ValueError("DIVIDEND requires a positive cash_amount")
        return self
