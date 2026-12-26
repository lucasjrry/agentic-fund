from datetime import datetime, timedelta
from decimal import Decimal

from src.data.protocol import MarketDataProvider
from src.desks.base import DEFAULT_COOLDOWN, DeskCycleResult
from src.desks.core_rebalancer import run_core_rebalancer
from src.desks.equities_swing import run_equities_swing
from src.desks.reasoner import Reasoner
from src.firm.workspace_snapshot import AccountSnapshot
from src.memory.store import SqliteStore
from src.schemas.desk import HoldingHorizon


def run_desk_cycle(
    store: SqliteStore,
    market_data: MarketDataProvider,
    reasoner: Reasoner,
    account: AccountSnapshot,
    *,
    fund_id,
    owner_id: str,
    agent_id,
    daily_pnl_pct: Decimal = Decimal("0"),
    now: datetime | None = None,
    cooldown: timedelta = DEFAULT_COOLDOWN,
) -> DeskCycleResult:
    desk = store.get_agent(fund_id, owner_id, agent_id)
    if desk is None:
        raise ValueError(f"agent {agent_id} was not found")
    from src.orchestration.session import desk_may_run

    if not desk_may_run(store, desk):
        outlook = store.get_market_outlook(fund_id, owner_id, agent_id)
        if outlook is None:
            raise ValueError("session is closed and no outlook is stored")
        return DeskCycleResult(
            memo=None,
            outlook=outlook,
            ticket=None,
            skipped_reason="session closed",
        )
    runner = (
        run_core_rebalancer if desk.holding_horizon == HoldingHorizon.CORE else run_equities_swing
    )
    return runner(
        store,
        market_data,
        reasoner,
        account,
        fund_id=fund_id,
        owner_id=owner_id,
        agent_id=agent_id,
        daily_pnl_pct=daily_pnl_pct,
        now=now,
        cooldown=cooldown,
    )
