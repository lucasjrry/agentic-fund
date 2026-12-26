from datetime import datetime
from decimal import Decimal
from uuid import UUID

from src.data.protocol import MarketDataProvider
from src.desks.base import DeskCycleResult, load_desk_context, refresh_outlook
from src.desks.reasoner import Reasoner
from src.desks.runner import run_desk_cycle
from src.execution.protocol import BrokerAdapter
from src.firm.workspace_snapshot import AccountSnapshot
from src.memory.store import SqliteStore
from src.orchestration.execute import execute_approved_ticket
from src.orchestration.session import desk_may_run
from src.schemas.common import utc_now
from src.schemas.outlook import MarketOutlook
from src.schemas.tickets import TicketStatus


def run_gated_desk_cycle(
    store: SqliteStore,
    market_data: MarketDataProvider,
    reasoner: Reasoner,
    account: AccountSnapshot,
    *,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
    daily_pnl_pct: Decimal = Decimal("0"),
    now: datetime | None = None,
    broker: BrokerAdapter | None = None,
    account_id: str | None = None,
    user_id: str | None = None,
    marks: dict[str, Decimal] | None = None,
) -> DeskCycleResult:
    desk = store.get_agent(fund_id, owner_id, agent_id)
    if desk is None:
        raise ValueError(f"agent {agent_id} was not found")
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
    result = run_desk_cycle(
        store,
        market_data,
        reasoner,
        account,
        fund_id=fund_id,
        owner_id=owner_id,
        agent_id=agent_id,
        daily_pnl_pct=daily_pnl_pct,
        now=now,
    )
    if broker is None or result.ticket is None or result.ticket.status != TicketStatus.APPROVED:
        return result
    if account_id is None or user_id is None or marks is None:
        raise ValueError("auto-execute requires account_id, user_id, and marks")
    executed = execute_approved_ticket(
        store,
        broker,
        result.ticket,
        account_id=account_id,
        user_id=user_id,
        marks=marks,
        daily_pnl_pct=daily_pnl_pct,
    )
    return DeskCycleResult(
        memo=result.memo,
        outlook=result.outlook,
        ticket=executed,
        skipped_reason=result.skipped_reason,
    )


def run_pre_market_cycle(
    store: SqliteStore,
    market_data: MarketDataProvider,
    reasoner: Reasoner,
    *,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
    now: datetime | None = None,
) -> MarketOutlook | None:
    desk = store.get_agent(fund_id, owner_id, agent_id)
    if desk is None:
        raise ValueError(f"agent {agent_id} was not found")
    if not desk_may_run(store, desk):
        return store.get_market_outlook(fund_id, owner_id, agent_id)
    as_of = now or utc_now()
    context = load_desk_context(
        store,
        market_data,
        fund_id=fund_id,
        owner_id=owner_id,
        agent_id=agent_id,
        tickers=[],
        daily_pnl_pct=Decimal("0"),
        now=as_of,
    )
    return refresh_outlook(store, market_data, reasoner, context)


def run_post_close_cycle(
    store: SqliteStore,
    market_data: MarketDataProvider,
    reasoner: Reasoner,
    account: AccountSnapshot,
    *,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
    daily_pnl_pct: Decimal = Decimal("0"),
    now: datetime | None = None,
    broker: BrokerAdapter | None = None,
    account_id: str | None = None,
    user_id: str | None = None,
    marks: dict[str, Decimal] | None = None,
) -> DeskCycleResult:
    return run_gated_desk_cycle(
        store,
        market_data,
        reasoner,
        account,
        fund_id=fund_id,
        owner_id=owner_id,
        agent_id=agent_id,
        daily_pnl_pct=daily_pnl_pct,
        now=now,
        broker=broker,
        account_id=account_id,
        user_id=user_id,
        marks=marks,
    )
