from decimal import Decimal
from uuid import uuid4

import pytest
from src.firm.risk_engine import evaluate_trade
from src.memory.errors import FundNotFoundError, LedgerError, ScopeError
from src.memory.snapshot import build_risk_snapshot
from src.memory.store import SqliteStore
from src.schemas import (
    LedgerEvent,
    LedgerEventType,
    PMAction,
    PMFeedback,
    RiskDecision,
    ThesisJournal,
    TradeSide,
)
from tests.test_schemas import _desk, _fund, _memo, _trade


def _store(tmp_path) -> SqliteStore:
    return SqliteStore(tmp_path / "fund.db")


def test_create_fund_records_opening_deposit_and_derives_cash(tmp_path) -> None:
    store = _store(tmp_path)
    fund = _fund()

    deposit = store.create_fund(fund, Decimal("100000"))

    assert deposit.event_type == LedgerEventType.DEPOSIT
    assert store.get_fund(fund.fund_id, fund.owner_id) == fund
    assert store.cash_balance(fund.fund_id, fund.owner_id) == Decimal("100000")
    assert store.positions(fund.fund_id, fund.owner_id) == []


def test_funds_are_isolated_on_a_shared_database(tmp_path) -> None:
    store = _store(tmp_path)
    fund_a = _fund(name="Fund A")
    fund_b = _fund(name="Fund B")
    store.create_fund(fund_a, Decimal("100000"))
    store.create_fund(fund_b, Decimal("25000"))

    assert store.cash_balance(fund_a.fund_id, fund_a.owner_id) == Decimal("100000")
    assert store.cash_balance(fund_b.fund_id, fund_b.owner_id) == Decimal("25000")
    assert {fund.fund_id for fund in store.list_funds(fund_a.owner_id)} == {
        fund_a.fund_id,
        fund_b.fund_id,
    }


def test_wrong_owner_cannot_read_another_funds_book(tmp_path) -> None:
    store = _store(tmp_path)
    fund = _fund()
    store.create_fund(fund, Decimal("100000"))

    with pytest.raises(ScopeError):
        store.cash_balance(fund.fund_id, "other-owner")
    with pytest.raises(FundNotFoundError):
        store.cash_balance(uuid4(), fund.owner_id)


def test_append_fill_derives_position_and_is_idempotent(tmp_path) -> None:
    store = _store(tmp_path)
    fund = _fund()
    desk = _desk(fund.fund_id)
    store.create_fund(fund, Decimal("100000"))
    store.save_agent(desk)
    fill = LedgerEvent(
        fund_id=fund.fund_id,
        event_type=LedgerEventType.FILL,
        cash_amount=Decimal("-1900"),
        ticker="AAPL",
        quantity=Decimal("10"),
        price=Decimal("190"),
        agent_id=desk.agent_id,
        side=TradeSide.BUY,
        idempotency_key="fill-1",
    )

    first = store.append_ledger_event(fill)
    second = store.append_ledger_event(fill)
    positions = store.positions(
        fund.fund_id,
        fund.owner_id,
        marks={"AAPL": Decimal("192")},
    )

    assert first.event_id == second.event_id
    assert store.cash_balance(fund.fund_id, fund.owner_id) == Decimal("98100")
    assert len(store.list_ledger_events(fund.fund_id, fund.owner_id)) == 2
    assert positions[0].quantity == Decimal("10")
    assert positions[0].avg_cost == Decimal("190")
    assert positions[0].unrealized_pnl == Decimal("20")


def test_ledger_rejects_over_withdrawal_and_oversell(tmp_path) -> None:
    store = _store(tmp_path)
    fund = _fund()
    desk = _desk(fund.fund_id)
    store.create_fund(fund, Decimal("1000"))
    store.save_agent(desk)

    with pytest.raises(LedgerError, match="cash negative"):
        store.append_ledger_event(
            LedgerEvent(
                fund_id=fund.fund_id,
                event_type=LedgerEventType.WITHDRAWAL,
                cash_amount=Decimal("1001"),
            )
        )

    store.append_ledger_event(
        LedgerEvent(
            fund_id=fund.fund_id,
            event_type=LedgerEventType.FILL,
            cash_amount=Decimal("-500"),
            ticker="AAPL",
            quantity=Decimal("5"),
            price=Decimal("100"),
            agent_id=desk.agent_id,
            side=TradeSide.BUY,
        )
    )
    with pytest.raises(LedgerError, match="open long"):
        store.append_ledger_event(
            LedgerEvent(
                fund_id=fund.fund_id,
                event_type=LedgerEventType.FILL,
                cash_amount=Decimal("600"),
                ticker="AAPL",
                quantity=Decimal("6"),
                price=Decimal("100"),
                agent_id=desk.agent_id,
                side=TradeSide.SELL,
            )
        )


def test_ledger_events_are_append_only(tmp_path) -> None:
    store = _store(tmp_path)
    fund = _fund()
    store.create_fund(fund, Decimal("100000"))
    event_id = store.list_ledger_events(fund.fund_id, fund.owner_id)[0].event_id

    with pytest.raises(Exception, match="append-only"):
        store._conn.execute(
            "UPDATE ledger_events SET payload = '{}' WHERE event_id = ?",
            (str(event_id),),
        )
    with pytest.raises(Exception, match="append-only"):
        store._conn.execute(
            "DELETE FROM ledger_events WHERE event_id = ?",
            (str(event_id),),
        )


def test_store_persists_agents_tickets_journal_and_feedback(tmp_path) -> None:
    store = _store(tmp_path)
    fund = _fund()
    desk = _desk(fund.fund_id)
    memo = _memo(fund.fund_id, desk.agent_id)
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    journal = ThesisJournal(
        fund_id=fund.fund_id,
        agent_id=desk.agent_id,
        ticker="AAPL",
        entry_thesis=ticket.thesis,
        bull_case=ticket.bull_case,
        bear_case=ticket.bear_case,
        invalidation=ticket.invalidation,
    )
    feedback = PMFeedback(
        fund_id=fund.fund_id,
        ticket_id=ticket.ticket_id,
        agent_id=desk.agent_id,
        action=PMAction.APPROVE,
        note="Size is acceptable",
    )
    store.create_fund(fund, Decimal("100000"))
    store.save_agent(desk)
    store.save_memo(memo)
    store.save_trade_ticket(ticket)
    store.save_thesis_journal(journal)
    store.save_pm_feedback(feedback)

    assert store.get_agent(fund.fund_id, fund.owner_id, desk.agent_id) == desk
    assert store.get_memo(fund.fund_id, fund.owner_id, memo.memo_id) == memo
    assert store.get_trade_ticket(fund.fund_id, fund.owner_id, ticket.ticket_id) == ticket
    assert store.get_thesis_journal(fund.fund_id, fund.owner_id, desk.agent_id, "AAPL") == journal
    assert store.list_pm_feedback(fund.fund_id, fund.owner_id) == [feedback]


def test_build_risk_snapshot_feeds_risk_engine(tmp_path) -> None:
    store = _store(tmp_path)
    fund = _fund()
    desk = _desk(fund.fund_id)
    memo = _memo(fund.fund_id, desk.agent_id)
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    store.create_fund(fund, Decimal("100000"))
    store.save_agent(desk)

    snapshot = build_risk_snapshot(
        store,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        marks={},
        daily_pnl_pct=Decimal("0"),
    )
    result = evaluate_trade(ticket, snapshot)

    assert snapshot.cash == Decimal("100000")
    assert snapshot.nav == Decimal("100000")
    assert result.decision == RiskDecision.APPROVE
