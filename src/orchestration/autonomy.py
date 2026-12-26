from decimal import Decimal

from src.memory.store import SqliteStore
from src.orchestration.models import CheckpointState, TicketCheckpoint
from src.schemas.fund import AutonomyTier, FundConfig
from src.schemas.tickets import (
    LifecycleAction,
    LifecycleTicket,
    RiskDecision,
    TicketStatus,
    TradeTicket,
)

TIER2_NOTIONAL_FRACTION = Decimal("0.25")
TIER2_NOTIONAL_CAP = Decimal("2500")
ZERO = Decimal("0")


def tier2_auto_notional_cap(fund: FundConfig) -> Decimal:
    return min(fund.max_notional_per_trade * TIER2_NOTIONAL_FRACTION, TIER2_NOTIONAL_CAP)


def route_ticket(
    store: SqliteStore,
    ticket: TradeTicket | LifecycleTicket,
    *,
    mark: Decimal,
) -> TradeTicket | LifecycleTicket:
    fund = store.get_fund(ticket.fund_id, ticket.owner_id)
    if fund is None:
        raise ValueError("fund must exist before autonomy routing")
    if ticket.status == TicketStatus.REJECTED:
        _save_checkpoint(store, ticket, CheckpointState.FAILED, "risk veto")
        return ticket
    if ticket.risk_check is None or ticket.risk_check.decision == RiskDecision.VETO:
        paused = _ensure_pending(store, ticket)
        _save_checkpoint(store, paused, CheckpointState.PAUSED_FOR_PM, "risk result requires PM")
        return paused

    if fund.autonomy_tier == AutonomyTier.TIER_1_FULL_APPROVAL:
        paused = _ensure_pending(store, ticket)
        _save_checkpoint(
            store, paused, CheckpointState.PAUSED_FOR_PM, "tier 1 requires PM approval"
        )
        return paused
    if fund.autonomy_tier == AutonomyTier.TIER_2_GUARDRAILED_AUTO and not _tier2_allows(
        store, fund, ticket, mark
    ):
        paused = _ensure_pending(store, ticket)
        _save_checkpoint(store, paused, CheckpointState.PAUSED_FOR_PM, "tier 2 escalated to PM")
        return paused

    approved = ticket.model_copy(update={"status": TicketStatus.APPROVED})
    _persist_ticket(store, approved)
    _save_checkpoint(store, approved, CheckpointState.READY_TO_EXECUTE, "autonomy cleared execute")
    return approved


def _tier2_allows(
    store: SqliteStore,
    fund: FundConfig,
    ticket: TradeTicket | LifecycleTicket,
    mark: Decimal,
) -> bool:
    if isinstance(ticket, LifecycleTicket) and ticket.action in {
        LifecycleAction.HOLD,
        LifecycleAction.ADJUST_STOP,
    }:
        return True
    held = any(
        position.agent_id == ticket.agent_id
        and position.ticker == ticket.ticker
        and position.quantity > ZERO
        for position in store.positions(ticket.fund_id, ticket.owner_id)
    )
    if not held:
        return False
    quantity = ticket.quantity if ticket.quantity is not None else ZERO
    if quantity <= ZERO or mark <= ZERO:
        return False
    return quantity * mark <= tier2_auto_notional_cap(fund)


def _ensure_pending(
    store: SqliteStore,
    ticket: TradeTicket | LifecycleTicket,
) -> TradeTicket | LifecycleTicket:
    if ticket.status == TicketStatus.PENDING_PM:
        return ticket
    paused = ticket.model_copy(update={"status": TicketStatus.PENDING_PM})
    return _persist_ticket(store, paused)


def _persist_ticket(
    store: SqliteStore,
    ticket: TradeTicket | LifecycleTicket,
) -> TradeTicket | LifecycleTicket:
    if isinstance(ticket, TradeTicket):
        return store.save_trade_ticket(ticket)
    return store.save_lifecycle_ticket(ticket)


def _save_checkpoint(
    store: SqliteStore,
    ticket: TradeTicket | LifecycleTicket,
    state: CheckpointState,
    detail: str,
) -> None:
    store.save_checkpoint(
        TicketCheckpoint(
            ticket_id=ticket.ticket_id,
            fund_id=ticket.fund_id,
            owner_id=ticket.owner_id,
            agent_id=ticket.agent_id,
            state=state,
            detail=detail,
        )
    )
