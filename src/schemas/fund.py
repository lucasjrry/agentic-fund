from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import Field

from src.schemas.common import OwnerId, SchemaModel, new_id


class AutonomyTier(StrEnum):
    TIER_1_FULL_APPROVAL = "tier_1_full_approval"
    TIER_2_GUARDRAILED_AUTO = "tier_2_guardrailed_auto"
    TIER_3_FULL_AUTONOMY = "tier_3_full_autonomy"


class PMMode(StrEnum):
    APPRENTICE = "apprentice"
    STANDARD = "standard"
    VETERAN = "veteran"


class FundConfig(SchemaModel):
    fund_id: UUID = Field(default_factory=new_id)
    owner_id: OwnerId
    name: str = Field(min_length=1)
    logo_url: str | None = None
    strategy_thesis: str = Field(min_length=1)
    target_return_pct: Decimal = Field(ge=0)
    max_gross_exposure: Decimal = Field(gt=0)
    max_net_exposure: Decimal = Field(gt=0)
    max_notional_per_trade: Decimal = Field(gt=0)
    max_notional_per_desk: Decimal = Field(gt=0)
    daily_drawdown_kill_switch_pct: Decimal = Field(gt=0)
    allowed_asset_classes: list[str] = Field(min_length=1)
    autonomy_tier: AutonomyTier = AutonomyTier.TIER_1_FULL_APPROVAL
    pm_mode: PMMode = PMMode.STANDARD
