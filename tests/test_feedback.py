from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from src.desks.equities_swing import run_equities_swing
from src.desks.reasoner import FakeReasoner
from src.memory.errors import StoreError
from src.memory.feedback import record_closed_trade, record_pm_action, retrieve_lessons
from src.memory.store import SqliteStore
from src.schemas import (
    PMAction,
    TicketStatus,
    TradeOutcome,
)
from src.schemas.desk import HoldingHorizon
from src.schemas.portfolio import ThesisJournal
from tests.test_desks import NOW, _account, _provider, _store_with_desk
from tests.test_schemas import _desk, _fund, _memo, _trade


def _ready_ticket(tmp_path):
    store = SqliteStore(tmp_path / "fund.db")
    fund = _fund()
    desk = _desk(fund.fund_id)
    memo = _memo(fund.fund_id, desk.agent_id)
    ticket = _trade(
        fund.fund_id,
        desk.agent_id,
        memo.memo_id,
        status=TicketStatus.PENDING_PM,
    )
    store.create_fund(fund, Decimal("100000"))
    store.save_agent(desk)
    store.save_memo(memo)
    store.save_trade_ticket(ticket)
    store.save_thesis_journal(
        ThesisJournal(
            fund_id=fund.fund_id,
            agent_id=desk.agent_id,
            ticker="AAPL",
            entry_thesis=ticket.thesis,
            bull_case=ticket.bull_case,
            bear_case=ticket.bear_case,
            invalidation=ticket.invalidation,
        )
    )
    return store, fund, desk, ticket


def test_record_pm_reject_and_resize_update_ticket_without_executing(tmp_path) -> None:
    store, fund, desk, ticket = _ready_ticket(tmp_path)

    feedback, rejected = record_pm_action(
        store,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        ticket_id=ticket.ticket_id,
        action=PMAction.REJECT,
        note="Size is too large for this tape",
    )
    assert feedback.action == PMAction.REJECT
    assert rejected.status == TicketStatus.REJECTED
    assert rejected.status != TicketStatus.EXECUTED
    assert store.list_ledger_events(fund.fund_id, fund.owner_id)[0].event_type.value == "DEPOSIT"

    pending = _trade(
        fund.fund_id,
        desk.agent_id,
        ticket.memo_id,
        status=TicketStatus.PENDING_PM,
        dedup_key="test:AAPL:buy-2",
    )
    store.save_trade_ticket(pending)
    resized_feedback, resized = record_pm_action(
        store,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        ticket_id=pending.ticket_id,
        action=PMAction.RESIZE_AND_APPROVE,
        note="Cut the add",
        resized_quantity=Decimal("4"),
    )
    assert resized_feedback.resized_quantity == Decimal("4")
    assert resized.quantity == Decimal("4")
    assert resized.status == TicketStatus.APPROVED
    assert resized.status != TicketStatus.EXECUTED


def test_closed_trade_review_survives_journal_overwrite(tmp_path) -> None:
    store, fund, desk, ticket = _ready_ticket(tmp_path)
    review = record_closed_trade(
        store,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        ticker="AAPL",
        outcome=TradeOutcome.LOSS,
        realized_pnl=Decimal("-120"),
        exit_reason="Stop hit after the breakout failed",
        lesson="Do not add after a failed breakout",
        closed_at=datetime(2026, 12, 20, tzinfo=UTC),
    )
    store.save_thesis_journal(
        ThesisJournal(
            fund_id=fund.fund_id,
            agent_id=desk.agent_id,
            ticker="AAPL",
            entry_thesis="New re-entry thesis after the close",
            bull_case=ticket.bull_case,
            bear_case=ticket.bear_case,
            invalidation=ticket.invalidation,
        )
    )

    saved = store.list_closed_trade_reviews(fund.fund_id, fund.owner_id, desk.agent_id, "AAPL")
    live = store.get_thesis_journal(fund.fund_id, fund.owner_id, desk.agent_id, "AAPL")
    assert saved == [review]
    assert live is not None
    assert live.entry_thesis == "New re-entry thesis after the close"
    with pytest.raises(Exception, match="append-only"):
        store._conn.execute(
            "UPDATE closed_trade_reviews SET payload = '{}' WHERE review_id = ?",
            (str(review.review_id),),
        )


def test_retrieve_lessons_are_scoped_and_rank_same_ticker_first(tmp_path) -> None:
    store, fund, desk, ticket = _ready_ticket(tmp_path)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id, name="Other Desk")
    store.create_fund(other_fund, Decimal("50000"))
    store.save_agent(other_desk)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    other_ticket = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        ticker="MSFT",
        status=TicketStatus.PENDING_PM,
        dedup_key="other:MSFT:buy",
    )
    store.save_memo(other_memo)
    store.save_trade_ticket(other_ticket)
    record_pm_action(
        store,
        fund_id=other_fund.fund_id,
        owner_id=other_fund.owner_id,
        ticket_id=other_ticket.ticket_id,
        action=PMAction.REJECT,
        note="Other fund lesson must stay isolated",
    )

    msft = _trade(
        fund.fund_id,
        desk.agent_id,
        ticket.memo_id,
        ticker="MSFT",
        status=TicketStatus.PENDING_PM,
        dedup_key="test:MSFT:buy",
    )
    store.save_trade_ticket(msft)
    record_pm_action(
        store,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        ticket_id=msft.ticket_id,
        action=PMAction.SNOOZE,
        note="Wait on MSFT",
    )
    record_pm_action(
        store,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        ticket_id=ticket.ticket_id,
        action=PMAction.REJECT,
        note="AAPL chase was late",
    )
    record_closed_trade(
        store,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        ticker="AAPL",
        outcome=TradeOutcome.LOSS,
        realized_pnl=Decimal("-80"),
        exit_reason="Invalidation hit",
        lesson="Honor the invalidation",
        closed_at=NOW - timedelta(days=1),
    )

    lessons = retrieve_lessons(
        store,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        ticker="AAPL",
    )
    assert lessons
    assert all("Other fund lesson" not in item for item in lessons)
    assert lessons[0].startswith("AAPL")
    assert any("MSFT SNOOZE" in item for item in lessons)


def test_later_desk_cycle_cites_feedback_memory(tmp_path) -> None:
    store, fund, desk = _store_with_desk(tmp_path, horizon=HoldingHorizon.SWING, style="Momentum")
    first = run_equities_swing(
        store,
        _provider({"AAPL": "100"}),
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        now=NOW,
    )
    assert first.ticket is not None
    record_pm_action(
        store,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        ticket_id=first.ticket.ticket_id,
        action=PMAction.REJECT,
        note="Do not chase AAPL after a late breakout",
    )

    second = run_equities_swing(
        store,
        _provider({"AAPL": "100"}),
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        now=NOW + timedelta(hours=25),
    )
    assert second.memo is not None
    assert any(item.tool_name == "feedback_memory" for item in second.memo.cited_tools)
    assert "Do not chase AAPL after a late breakout" in second.memo.bull_case
    assert second.ticket is not None
    assert second.ticket.status == TicketStatus.PENDING_PM


def test_closed_review_requires_live_journal(tmp_path) -> None:
    store = SqliteStore(tmp_path / "fund.db")
    fund = _fund()
    desk = _desk(fund.fund_id)
    store.create_fund(fund, Decimal("100000"))
    store.save_agent(desk)
    with pytest.raises(StoreError, match="thesis journal"):
        record_closed_trade(
            store,
            fund_id=fund.fund_id,
            owner_id=fund.owner_id,
            agent_id=desk.agent_id,
            ticker="AAPL",
            outcome=TradeOutcome.SCRATCH,
            realized_pnl=Decimal("0"),
            exit_reason="Flat exit",
            lesson="No edge",
        )
