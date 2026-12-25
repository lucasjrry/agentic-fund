from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import Field, model_validator

from src.schemas.common import AwareDatetime, OwnerId, SchemaModel, new_id, utc_now
from src.schemas.desk import HoldingHorizon
from src.schemas.research import ToolCitation


class TradeSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


class LifecycleAction(StrEnum):
    HOLD = "HOLD"
    TRIM = "TRIM"
    ADD = "ADD"
    ADJUST_STOP = "ADJUST_STOP"
    CLOSE = "CLOSE"


class TicketStatus(StrEnum):
    PENDING_RISK = "pending_risk"
    PENDING_PM = "pending_pm"
    APPROVED = "approved"
    REJECTED = "rejected"
    SNOOZED = "snoozed"
    EXECUTED = "executed"
    CANCELLED = "cancelled"


class RiskDecision(StrEnum):
    APPROVE = "Approve"
    VETO = "Veto"
    RESIZE = "Resize"


class RiskCheckResult(SchemaModel):
    decision: RiskDecision
    explanation: str = Field(min_length=1)
    resized_quantity: Decimal | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def resize_requires_quantity(self) -> "RiskCheckResult":
        if self.decision == RiskDecision.RESIZE and self.resized_quantity is None:
            raise ValueError("Resize requires resized_quantity")
        return self


class TradeTicket(SchemaModel):
    ticket_id: UUID = Field(default_factory=new_id)
    fund_id: UUID
    owner_id: OwnerId
    agent_id: UUID
    memo_id: UUID
    ticker: str = Field(min_length=1)
    side: TradeSide
    quantity: Decimal = Field(gt=0)
    target_entry: Decimal = Field(gt=0)
    stop_loss: Decimal = Field(gt=0)
    take_profit: Decimal = Field(gt=0)
    holding_horizon: HoldingHorizon
    thesis: str = Field(min_length=1)
    bull_case: str = Field(min_length=1)
    bear_case: str = Field(min_length=1)
    invalidation: str = Field(min_length=1)
    portfolio_impact: str = Field(min_length=1)
    confidence: Decimal = Field(ge=0, le=1)
    cited_tools: list[ToolCitation] = Field(min_length=1)
    risk_check: RiskCheckResult | None = None
    status: TicketStatus = TicketStatus.PENDING_RISK
    created_at: AwareDatetime = Field(default_factory=utc_now)


class LifecycleTicket(SchemaModel):
    ticket_id: UUID = Field(default_factory=new_id)
    fund_id: UUID
    owner_id: OwnerId
    agent_id: UUID
    ticker: str = Field(min_length=1)
    action: LifecycleAction
    quantity: Decimal | None = Field(default=None, gt=0)
    new_stop: Decimal | None = Field(default=None, gt=0)
    thesis_review: str = Field(min_length=1)
    cited_tools: list[ToolCitation] = Field(min_length=1)
    risk_check: RiskCheckResult | None = None
    status: TicketStatus = TicketStatus.PENDING_RISK
    created_at: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def action_requires_fields(self) -> "LifecycleTicket":
        if self.action in {LifecycleAction.TRIM, LifecycleAction.ADD} and self.quantity is None:
            raise ValueError(f"{self.action} requires quantity")
        if self.action == LifecycleAction.ADJUST_STOP and self.new_stop is None:
            raise ValueError("ADJUST_STOP requires new_stop")
        return self
