from collections.abc import Mapping
from decimal import Decimal
from uuid import UUID

from src.firm.snapshot import RiskSnapshot
from src.memory.errors import FundNotFoundError, LedgerError
from src.memory.ledger import market_value
from src.memory.store import SqliteStore


def build_risk_snapshot(
    store: SqliteStore,
    *,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
    marks: Mapping[str, Decimal],
    daily_pnl_pct: Decimal,
) -> RiskSnapshot:
    fund = store.get_fund(fund_id, owner_id)
    if fund is None:
        raise FundNotFoundError(f"fund {fund_id} was not found")
    desk = store.get_agent(fund_id, owner_id, agent_id)
    if desk is None:
        raise FundNotFoundError(f"agent {agent_id} was not found on fund {fund_id}")

    cash = store.cash_balance(fund_id, owner_id)
    positions = store.positions(fund_id, owner_id, marks=marks)
    try:
        nav = cash + market_value(positions)
    except LedgerError as exc:
        raise LedgerError("risk snapshot requires a mark on every open position") from exc
    return RiskSnapshot(
        fund=fund,
        desk=desk,
        cash=cash,
        nav=nav,
        daily_pnl_pct=daily_pnl_pct,
        positions=positions,
    )
