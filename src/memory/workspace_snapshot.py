from collections.abc import Mapping
from decimal import Decimal

from src.firm.workspace_snapshot import AccountSnapshot, WorkspaceSnapshot
from src.memory.errors import ScopeError
from src.memory.store import SqliteStore
from src.schemas.portfolio import Position
from src.schemas.tickets import LifecycleTicket, TradeTicket


def build_workspace_snapshot(
    store: SqliteStore,
    *,
    owner_id: str,
    account: AccountSnapshot,
    marks: Mapping[str, Decimal] | None = None,
) -> WorkspaceSnapshot:
    if account.owner_id != owner_id:
        raise ScopeError("account snapshot owner_id must match the workspace owner")

    trade_tickets: list[TradeTicket] = []
    lifecycle_tickets: list[LifecycleTicket] = []
    positions: list[Position] = []
    for fund in store.list_funds(owner_id):
        trade_tickets.extend(store.list_trade_tickets(fund.fund_id, owner_id))
        lifecycle_tickets.extend(store.list_lifecycle_tickets(fund.fund_id, owner_id))
        positions.extend(store.positions(fund.fund_id, owner_id, marks=marks))

    return WorkspaceSnapshot(
        owner_id=owner_id,
        account=account,
        trade_tickets=trade_tickets,
        lifecycle_tickets=lifecycle_tickets,
        positions=positions,
        marks=dict(marks or {}),
    )
