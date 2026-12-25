from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import Field, model_validator

from src.schemas.common import AwareDatetime, FrozenSchemaModel, OwnerId, new_id, utc_now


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
    idempotency_key: str | None = None

    @model_validator(mode="after")
    def validate_event_fields(self) -> "LedgerEvent":
        if self.event_type in {LedgerEventType.DEPOSIT, LedgerEventType.WITHDRAWAL}:
            if self.cash_amount <= 0:
                raise ValueError(f"{self.event_type} requires a positive cash_amount")
        if self.event_type == LedgerEventType.FILL:
            if not self.ticker or self.quantity is None or self.price is None:
                raise ValueError("FILL requires ticker, quantity, and price")
        return self
