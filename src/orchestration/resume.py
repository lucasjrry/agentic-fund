from decimal import Decimal
from uuid import UUID

from src.execution.protocol import BrokerAdapter
from src.memory.feedback import record_pm_action
from src.memory.store import SqliteStore
from src.orchestration.execute import execute_approved_ticket
from src.schemas.portfolio import PMAction
from src.schemas.tickets import LifecycleTicket, TicketStatus, TradeTicket

ZERO = Decimal("0")


def resume_ticket(
    store: SqliteStore,
    broker: BrokerAdapter,
    *,
    fund_id: UUID,
    owner_id: str,
    ticket_id: UUID,
    action: PMAction,
    account_id: str,
    user_id: str,
    marks: dict[str, Decimal],
    note: str | None = None,
    resized_quantity: Decimal | None = None,
    daily_pnl_pct: Decimal = ZERO,
) -> TradeTicket | LifecycleTicket:
    _feedback, ticket = record_pm_action(
        store,
        fund_id=fund_id,
        owner_id=owner_id,
        ticket_id=ticket_id,
        action=action,
        note=note,
        resized_quantity=resized_quantity,
    )
    if ticket.status != TicketStatus.APPROVED:
        return ticket
    return execute_approved_ticket(
        store,
        broker,
        ticket,
        account_id=account_id,
        user_id=user_id,
        marks=marks,
        daily_pnl_pct=daily_pnl_pct,
    )
