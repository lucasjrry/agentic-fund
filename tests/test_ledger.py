from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from src.memory.errors import LedgerError
from src.memory.ledger import cash_balance, derive_positions, realized_pnl
from src.memory.performance import ValuationPoint, fund_performance, time_weighted_return
from src.schemas import LedgerEvent, LedgerEventType, TradeSide
from tests.test_schemas import _fund


def _ts(minutes: int) -> datetime:
    return datetime(2026, 1, 2, 15, 0, tzinfo=UTC) + timedelta(minutes=minutes)


def _deposit(fund, amount: str, minutes: int, **overrides: object) -> LedgerEvent:
    payload = {
        "fund_id": fund.fund_id,
        "owner_id": fund.owner_id,
        "event_type": LedgerEventType.DEPOSIT,
        "cash_amount": Decimal(amount),
        "occurred_at": _ts(minutes),
    }
    payload.update(overrides)
    return LedgerEvent.model_validate(payload)


def _withdraw(fund, amount: str, minutes: int) -> LedgerEvent:
    return LedgerEvent(
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        event_type=LedgerEventType.WITHDRAWAL,
        cash_amount=Decimal(amount),
        occurred_at=_ts(minutes),
    )


def _fill(
    fund,
    agent_id,
    *,
    side: TradeSide,
    quantity: str,
    price: str,
    minutes: int,
    fee: str | None = None,
    ticker: str = "AAPL",
) -> LedgerEvent:
    qty = Decimal(quantity)
    px = Decimal(price)
    cash_amount = -(qty * px) if side == TradeSide.BUY else qty * px
    return LedgerEvent(
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        event_type=LedgerEventType.FILL,
        cash_amount=cash_amount,
        ticker=ticker,
        quantity=qty,
        price=px,
        fee=None if fee is None else Decimal(fee),
        agent_id=agent_id,
        side=side,
        occurred_at=_ts(minutes),
    )


def test_cash_balance_applies_signed_event_effects() -> None:
    fund = _fund()
    agent_id = uuid4()
    events = [
        _deposit(fund, "100000", 0),
        _fill(fund, agent_id, side=TradeSide.BUY, quantity="10", price="190", minutes=1),
        LedgerEvent(
            fund_id=fund.fund_id,
            event_type=LedgerEventType.FEE,
            cash_amount=Decimal("-5"),
            occurred_at=_ts(2),
        ),
        LedgerEvent(
            fund_id=fund.fund_id,
            event_type=LedgerEventType.DIVIDEND,
            cash_amount=Decimal("20"),
            ticker="AAPL",
            occurred_at=_ts(3),
        ),
        _fill(
            fund,
            agent_id,
            side=TradeSide.SELL,
            quantity="4",
            price="200",
            minutes=4,
            fee="1",
        ),
        _withdraw(fund, "1000", 5),
    ]

    assert cash_balance(events) == Decimal("97914")


def test_positions_are_derived_per_agent_and_use_average_cost() -> None:
    fund = _fund()
    desk_a = uuid4()
    desk_b = uuid4()
    events = [
        _deposit(fund, "100000", 0),
        _fill(fund, desk_a, side=TradeSide.BUY, quantity="10", price="100", minutes=1),
        _fill(fund, desk_a, side=TradeSide.BUY, quantity="10", price="120", minutes=2),
        _fill(fund, desk_b, side=TradeSide.BUY, quantity="5", price="100", minutes=3),
        _fill(fund, desk_a, side=TradeSide.SELL, quantity="5", price="130", minutes=4),
    ]

    positions = derive_positions(
        events,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        marks={"AAPL": Decimal("140")},
    )
    by_agent = {position.agent_id: position for position in positions}

    assert by_agent[desk_a].quantity == Decimal("15")
    assert by_agent[desk_a].avg_cost == Decimal("110")
    assert by_agent[desk_a].unrealized_pnl == Decimal("450")
    assert by_agent[desk_b].quantity == Decimal("5")
    assert realized_pnl(events, fund_id=fund.fund_id, owner_id=fund.owner_id) == Decimal("100")


def test_oversell_is_rejected() -> None:
    fund = _fund()
    agent_id = uuid4()
    events = [
        _deposit(fund, "100000", 0),
        _fill(fund, agent_id, side=TradeSide.BUY, quantity="10", price="100", minutes=1),
        _fill(fund, agent_id, side=TradeSide.SELL, quantity="11", price="100", minutes=2),
    ]

    with pytest.raises(LedgerError, match="open long"):
        derive_positions(events, fund_id=fund.fund_id, owner_id=fund.owner_id)


def test_twr_ignores_midstream_deposit() -> None:
    fund = _fund()
    events = [
        _deposit(fund, "100000", 0),
        _deposit(fund, "50000", 10),
    ]
    valuations = [
        ValuationPoint(as_of=_ts(0), marks={}),
        ValuationPoint(as_of=_ts(10), marks={}),
    ]

    twr = time_weighted_return(
        events,
        valuations,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
    )
    performance = fund_performance(
        fund=fund,
        events=events,
        marks={},
        valuations=valuations,
    )

    assert twr == Decimal("0")
    assert performance.nav == Decimal("150000")
    assert performance.total_pnl == Decimal("0")
    assert performance.target_progress == Decimal("0")


def test_twr_compounds_across_deposit_and_price_move() -> None:
    fund = _fund(target_return_pct=Decimal("20"))
    agent_id = uuid4()
    events = [
        _deposit(fund, "100000", 0),
        _fill(fund, agent_id, side=TradeSide.BUY, quantity="100", price="100", minutes=1),
        _deposit(fund, "110000", 20),
    ]
    valuations = [
        ValuationPoint(as_of=_ts(0), marks={}),
        ValuationPoint(as_of=_ts(10), marks={"AAPL": Decimal("110")}),
        ValuationPoint(as_of=_ts(30), marks={"AAPL": Decimal("121")}),
    ]

    twr = time_weighted_return(
        events,
        valuations,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
    )
    performance = fund_performance(
        fund=fund,
        events=events,
        marks={"AAPL": Decimal("121")},
        valuations=valuations,
    )

    # t0-t10: 100000 -> 101000 after the mark to 110.
    # Deposit 110000 at NAV 101000 leaves 211000.
    # t30: cash 200000 + 100 * 121 = 212100.
    expected = (Decimal("1.01") * (Decimal("212100") / Decimal("211000"))) - Decimal("1")
    assert twr == expected
    assert performance.nav == Decimal("212100")
    assert performance.total_pnl == Decimal("2100")
    assert performance.target_progress == (expected * Decimal("100")) / Decimal("20")
