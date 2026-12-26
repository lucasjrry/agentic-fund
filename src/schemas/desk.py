from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import Field

from src.schemas.common import OwnerId, SchemaModel, new_id


class AgentRole(StrEnum):
    RESEARCH_ANALYST = "research_analyst"
    PORTFOLIO_MANAGER = "portfolio_manager"
    RISK_OFFICER = "risk_officer"


class HoldingHorizon(StrEnum):
    TACTICAL = "tactical"
    SWING = "swing"
    CORE = "core"


class RunPolicy(StrEnum):
    SESSION_ONLY = "session_only"
    ALWAYS_ON = "always_on"


class AgentDeskConfig(SchemaModel):
    agent_id: UUID = Field(default_factory=new_id)
    fund_id: UUID
    owner_id: OwnerId
    name: str = Field(min_length=1)
    role: AgentRole
    asset_category: str = Field(min_length=1)
    strategy_style: str = Field(min_length=1)
    holding_horizon: HoldingHorizon
    risk_appetite: int = Field(ge=1, le=5)
    sub_book_budget_pct: Decimal = Field(gt=0, le=100)
    mandate: str = Field(min_length=1)
    run_policy: RunPolicy = RunPolicy.SESSION_ONLY
