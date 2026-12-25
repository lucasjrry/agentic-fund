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


class DecisionTraceStep(StrEnum):
    DATA_PULLED = "Data Pulled"
    BULL_CASE = "Bull Case"
    BEAR_CASE = "Bear Case"
    AI_PM_SYNTHESIS = "AI PM Synthesis"
    RISK_OFFICER_CHECK = "Risk Officer Check"
    PM_ACTION = "PM Action"


REQUIRED_TRACE_STEPS = (
    DecisionTraceStep.DATA_PULLED,
    DecisionTraceStep.BULL_CASE,
    DecisionTraceStep.BEAR_CASE,
    DecisionTraceStep.AI_PM_SYNTHESIS,
    DecisionTraceStep.RISK_OFFICER_CHECK,
    DecisionTraceStep.PM_ACTION,
)


class DecisionTraceEntry(SchemaModel):
    step: DecisionTraceStep
    detail: str = Field(min_length=1)


def pending_decision_trace(
    *,
    data_pulled: str = "Tool outputs cited on the ticket",
    bull_case: str = "Bull case recorded on the ticket",
    bear_case: str = "Bear case recorded on the ticket",
    synthesis: str = "AI PM synthesis recorded on the ticket",
    risk_check: str = "Risk officer check pending",
    pm_action: str = "Awaiting PM approval",
) -> list[DecisionTraceEntry]:
    return [
        DecisionTraceEntry(step=DecisionTraceStep.DATA_PULLED, detail=data_pulled),
        DecisionTraceEntry(step=DecisionTraceStep.BULL_CASE, detail=bull_case),
        DecisionTraceEntry(step=DecisionTraceStep.BEAR_CASE, detail=bear_case),
        DecisionTraceEntry(step=DecisionTraceStep.AI_PM_SYNTHESIS, detail=synthesis),
        DecisionTraceEntry(step=DecisionTraceStep.RISK_OFFICER_CHECK, detail=risk_check),
        DecisionTraceEntry(step=DecisionTraceStep.PM_ACTION, detail=pm_action),
    ]


def require_decision_trace(trace: list[DecisionTraceEntry]) -> list[DecisionTraceEntry]:
    steps = tuple(entry.step for entry in trace)
    if steps != REQUIRED_TRACE_STEPS:
        raise ValueError("decision_trace must follow the required pipeline order")
    return trace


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
    decision_trace: list[DecisionTraceEntry] = Field(min_length=6)
    dedup_key: str = Field(min_length=1)
    risk_check: RiskCheckResult | None = None
    status: TicketStatus = TicketStatus.PENDING_RISK
    created_at: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def validate_decision_trace(self) -> "TradeTicket":
        require_decision_trace(self.decision_trace)
        return self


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
    decision_trace: list[DecisionTraceEntry] = Field(min_length=6)
    dedup_key: str = Field(min_length=1)
    risk_check: RiskCheckResult | None = None
    status: TicketStatus = TicketStatus.PENDING_RISK
    created_at: AwareDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def action_requires_fields(self) -> "LifecycleTicket":
        if self.action in {LifecycleAction.TRIM, LifecycleAction.ADD} and self.quantity is None:
            raise ValueError(f"{self.action} requires quantity")
        if self.action == LifecycleAction.ADJUST_STOP and self.new_stop is None:
            raise ValueError("ADJUST_STOP requires new_stop")
        require_decision_trace(self.decision_trace)
        return self
