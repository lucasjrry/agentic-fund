from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from src.memory.errors import StoreError
from src.memory.store import SqliteStore
from src.schemas.common import utc_now
from src.schemas.portfolio import (
    ClosedTradeReview,
    PMAction,
    PMFeedback,
    TradeOutcome,
)
from src.schemas.tickets import (
    DecisionTraceEntry,
    DecisionTraceStep,
    LifecycleTicket,
    TicketStatus,
    TradeTicket,
)

DEFAULT_LESSON_LIMIT = 5
_STATUS_FOR_ACTION = {
    PMAction.APPROVE: TicketStatus.APPROVED,
    PMAction.RESIZE_AND_APPROVE: TicketStatus.APPROVED,
    PMAction.SNOOZE: TicketStatus.SNOOZED,
    PMAction.REJECT: TicketStatus.REJECTED,
}


@dataclass(frozen=True)
class Lesson:
    text: str
    ticker: str | None
    created_at: datetime
    same_ticker: bool
    high_priority: bool


def record_pm_action(
    store: SqliteStore,
    *,
    fund_id: UUID,
    owner_id: str,
    ticket_id: UUID,
    action: PMAction,
    note: str | None = None,
    resized_quantity: Decimal | None = None,
    broker: object | None = None,
    account_id: str | None = None,
    user_id: str | None = None,
    marks: dict[str, Decimal] | None = None,
    daily_pnl_pct: Decimal = Decimal("0"),
) -> tuple[PMFeedback, TradeTicket | LifecycleTicket]:
    ticket = _load_ticket(store, fund_id, owner_id, ticket_id)
    if ticket.status != TicketStatus.PENDING_PM:
        raise StoreError("PM action requires a pending_pm ticket")
    if action == PMAction.RESIZE_AND_APPROVE and resized_quantity is None:
        raise StoreError("RESIZE_AND_APPROVE requires resized_quantity")

    feedback = PMFeedback(
        fund_id=fund_id,
        owner_id=owner_id,
        ticket_id=ticket.ticket_id,
        agent_id=ticket.agent_id,
        action=action,
        note=note,
        resized_quantity=resized_quantity,
    )
    store.save_pm_feedback(feedback)

    updates: dict[str, object] = {
        "status": _STATUS_FOR_ACTION[action],
        "decision_trace": _with_pm_action(ticket, action, note, resized_quantity),
    }
    if action == PMAction.RESIZE_AND_APPROVE:
        updates["quantity"] = resized_quantity
    updated = ticket.model_copy(update=updates)
    if isinstance(updated, TradeTicket):
        store.save_trade_ticket(updated)
    else:
        store.save_lifecycle_ticket(updated)
    if broker is not None and updated.status.value == "approved":
        from src.orchestration.execute import execute_approved_ticket

        if account_id is None or user_id is None or marks is None:
            raise StoreError("execute after PM approval requires account_id, user_id, and marks")
        updated = execute_approved_ticket(
            store,
            broker,
            updated,
            account_id=account_id,
            user_id=user_id,
            marks=marks,
            daily_pnl_pct=daily_pnl_pct,
        )
    return feedback, updated


def record_closed_trade(
    store: SqliteStore,
    *,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
    ticker: str,
    outcome: TradeOutcome,
    realized_pnl: Decimal,
    exit_reason: str,
    lesson: str,
    closed_at: datetime | None = None,
) -> ClosedTradeReview:
    journal = store.get_thesis_journal(fund_id, owner_id, agent_id, ticker)
    if journal is None:
        journal = store.get_thesis_journal(fund_id, owner_id, agent_id, ticker.strip().upper())
    if journal is None:
        raise StoreError(f"no live thesis journal for {ticker}")
    review = ClosedTradeReview(
        fund_id=fund_id,
        owner_id=owner_id,
        agent_id=agent_id,
        ticker=journal.ticker,
        entry_thesis=journal.entry_thesis,
        bull_case=journal.bull_case,
        bear_case=journal.bear_case,
        invalidation=journal.invalidation,
        outcome=outcome,
        realized_pnl=realized_pnl,
        exit_reason=exit_reason,
        lesson=lesson,
        closed_at=closed_at or utc_now(),
    )
    return store.save_closed_trade_review(review)


def retrieve_lessons(
    store: SqliteStore,
    *,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
    ticker: str | None = None,
    limit: int = DEFAULT_LESSON_LIMIT,
) -> list[str]:
    wanted = ticker.strip().upper() if ticker else None
    lessons = [
        *_feedback_lessons(store, fund_id, owner_id, agent_id, wanted),
        *_closed_trade_lessons(store, fund_id, owner_id, agent_id, wanted),
    ]
    ranked = sorted(
        lessons,
        key=lambda item: (item.same_ticker, item.high_priority, item.created_at),
        reverse=True,
    )
    return [item.text for item in ranked[:limit]]


def lesson_citation_summary(lessons: list[str] | tuple[str, ...]) -> str:
    if not lessons:
        return "feedback_memory no prior lessons"
    return "feedback_memory lessons: " + " | ".join(lessons)


def _load_ticket(
    store: SqliteStore,
    fund_id: UUID,
    owner_id: str,
    ticket_id: UUID,
) -> TradeTicket | LifecycleTicket:
    trade = store.get_trade_ticket(fund_id, owner_id, ticket_id)
    if trade is not None:
        return trade
    lifecycle = store.get_lifecycle_ticket(fund_id, owner_id, ticket_id)
    if lifecycle is not None:
        return lifecycle
    raise StoreError(f"ticket {ticket_id} was not found")


def _with_pm_action(
    ticket: TradeTicket | LifecycleTicket,
    action: PMAction,
    note: str | None,
    resized_quantity: Decimal | None,
) -> list[DecisionTraceEntry]:
    detail = f"PM {action.value}"
    if resized_quantity is not None:
        detail += f" quantity {resized_quantity}"
    if note:
        detail += f": {note}"
    return [
        entry
        if entry.step != DecisionTraceStep.PM_ACTION
        else DecisionTraceEntry(step=entry.step, detail=detail)
        for entry in ticket.decision_trace
    ]


def _feedback_lessons(
    store: SqliteStore,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
    ticker: str | None,
) -> list[Lesson]:
    lessons: list[Lesson] = []
    tickets = {
        item.ticket_id: item
        for item in (
            *store.list_trade_tickets(fund_id, owner_id),
            *store.list_lifecycle_tickets(fund_id, owner_id),
        )
        if item.agent_id == agent_id
    }
    for feedback in store.list_pm_feedback_for_agent(fund_id, owner_id, agent_id):
        ticket = tickets.get(feedback.ticket_id)
        ticket_ticker = ticket.ticker.strip().upper() if ticket is not None else None
        note = feedback.note or "no note"
        text = f"{ticket_ticker or 'ticket'} {feedback.action.value}: {note}"
        if feedback.resized_quantity is not None:
            text += f" resized_quantity {feedback.resized_quantity}"
        lessons.append(
            Lesson(
                text=text,
                ticker=ticket_ticker,
                created_at=feedback.created_at,
                same_ticker=ticker is not None and ticket_ticker == ticker,
                high_priority=feedback.action in {PMAction.REJECT, PMAction.RESIZE_AND_APPROVE},
            )
        )
    return lessons


def _closed_trade_lessons(
    store: SqliteStore,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
    ticker: str | None,
) -> list[Lesson]:
    lessons: list[Lesson] = []
    for review in store.list_closed_trade_reviews(fund_id, owner_id, agent_id):
        text = (
            f"{review.ticker} closed {review.outcome.value} "
            f"realized_pnl {review.realized_pnl}: {review.exit_reason}. "
            f"Lesson: {review.lesson}"
        )
        lessons.append(
            Lesson(
                text=text,
                ticker=review.ticker,
                created_at=review.closed_at,
                same_ticker=ticker is not None and review.ticker == ticker,
                high_priority=review.outcome == TradeOutcome.LOSS,
            )
        )
    return lessons
