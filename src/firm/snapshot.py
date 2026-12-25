from decimal import Decimal

from pydantic import Field

from src.schemas.common import SchemaModel
from src.schemas.desk import AgentDeskConfig
from src.schemas.fund import FundConfig
from src.schemas.portfolio import Position


class RiskSnapshot(SchemaModel):
    """Caller-supplied book state for a deterministic risk check.

    Cash, NAV, and positions are inputs. The engine does not read a ledger or
    persist balances.
    """

    fund: FundConfig
    desk: AgentDeskConfig
    cash: Decimal
    nav: Decimal
    daily_pnl_pct: Decimal = Field(description="Session P&L in percent points; negative is a loss")
    positions: list[Position] = Field(default_factory=list)
