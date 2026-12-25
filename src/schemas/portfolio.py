from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from src.schemas.common import AwareDatetime, OwnerId, SchemaModel, new_id, utc_now


class PMAction(StrEnum):
    APPROVE = "APPROVE"
    RESIZE_AND_APPROVE = "RESIZE_AND_APPROVE"
    SNOOZE = "SNOOZE"
    REJECT = "REJECT"


class Position(SchemaModel):
    """Read model derived from ledger events. This schema does not compute values."""

    fund_id: UUID
    owner_id: OwnerId
    agent_id: UUID
    ticker: str = Field(min_length=1)
    quantity: Decimal
    avg_cost: Decimal = Field(ge=0)
    market_price: Decimal | None = Field(default=None, gt=0)
    unrealized_pnl: Decimal | None = None


class ThesisJournal(SchemaModel):
    journal_id: UUID = Field(default_factory=new_id)
    fund_id: UUID
    owner_id: OwnerId
    agent_id: UUID
    ticker: str = Field(min_length=1)
    entry_thesis: str = Field(min_length=1)
    bull_case: str = Field(min_length=1)
    bear_case: str = Field(min_length=1)
    invalidation: str = Field(min_length=1)
    notes: list[str] = Field(default_factory=list)
    updated_at: AwareDatetime = Field(default_factory=utc_now)


class PMFeedback(SchemaModel):
    feedback_id: UUID = Field(default_factory=new_id)
    fund_id: UUID
    owner_id: OwnerId
    ticket_id: UUID
    agent_id: UUID
    action: PMAction
    note: str | None = None
    resized_quantity: Decimal | None = Field(default=None, gt=0)
    created_at: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def resize_requires_quantity(self) -> "PMFeedback":
        if self.action == PMAction.RESIZE_AND_APPROVE and self.resized_quantity is None:
            raise ValueError("RESIZE_AND_APPROVE requires resized_quantity")
        return self


class TradeOutcome(StrEnum):
    WIN = "win"
    LOSS = "loss"
    SCRATCH = "scratch"


class ClosedTradeReview(SchemaModel):
    review_id: UUID = Field(default_factory=new_id)
    fund_id: UUID
    owner_id: OwnerId
    agent_id: UUID
    ticker: str = Field(min_length=1)
    entry_thesis: str = Field(min_length=1)
    bull_case: str = Field(min_length=1)
    bear_case: str = Field(min_length=1)
    invalidation: str = Field(min_length=1)
    outcome: TradeOutcome
    realized_pnl: Decimal
    exit_reason: str = Field(min_length=1)
    lesson: str = Field(min_length=1)
    closed_at: AwareDatetime = Field(default_factory=utc_now)

    @field_validator("ticker")
    @classmethod
    def uppercase_ticker(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("ticker must be non-empty")
        return cleaned
