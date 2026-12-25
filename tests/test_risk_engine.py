from decimal import Decimal
from uuid import uuid4

from src.firm.exposure import (
    apply_quantity_delta,
    gross_exposure_ratio,
    net_exposure_ratio,
)
from src.firm.risk_engine import evaluate_lifecycle, evaluate_trade
from src.firm.snapshot import RiskSnapshot
from src.schemas import (
    LifecycleAction,
    LifecycleTicket,
    Position,
    RiskDecision,
    TradeSide,
)
from src.schemas.tickets import pending_decision_trace
from tests.test_schemas import _citation, _desk, _fund, _memo, _trade


def _position(fund, desk, **overrides: object) -> Position:
    payload = {
        "fund_id": fund.fund_id,
        "owner_id": fund.owner_id,
        "agent_id": desk.agent_id,
        "ticker": "AAPL",
        "quantity": Decimal("10"),
        "avg_cost": Decimal("190"),
        "market_price": Decimal("190"),
        "unrealized_pnl": Decimal("0"),
    }
    payload.update(overrides)
    return Position.model_validate(payload)


def _book(fund=None, desk=None, **overrides: object):
    fund = fund or _fund()
    desk = desk or _desk(fund.fund_id)
    memo = _memo(fund.fund_id, desk.agent_id)
    snapshot_payload = {
        "fund": fund,
        "desk": desk,
        "cash": Decimal("100000"),
        "nav": Decimal("100000"),
        "daily_pnl_pct": Decimal("0"),
        "positions": [],
    }
    snapshot_payload.update(overrides)
    snapshot = RiskSnapshot.model_validate(snapshot_payload)
    return fund, desk, memo, snapshot


def _lifecycle(fund, desk, **overrides: object) -> LifecycleTicket:
    payload = {
        "fund_id": fund.fund_id,
        "agent_id": desk.agent_id,
        "ticker": "AAPL",
        "action": LifecycleAction.HOLD,
        "thesis_review": "Thesis remains intact after the latest close",
        "cited_tools": [_citation()],
        "decision_trace": pending_decision_trace(),
        "dedup_key": "test:AAPL:lifecycle",
    }
    payload.update(overrides)
    return LifecycleTicket.model_validate(payload)


def test_approve_trade_inside_limits() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)

    result = evaluate_trade(ticket, snapshot)

    assert result.decision == RiskDecision.APPROVE
    assert result.resized_quantity is None


def test_veto_disallowed_asset_class() -> None:
    fund = _fund()
    desk = _desk(fund.fund_id, asset_category="Options")
    _, _, memo, snapshot = _book(fund=fund, desk=desk)
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)

    result = evaluate_trade(ticket, snapshot)

    assert result.decision == RiskDecision.VETO
    assert "asset" in result.explanation.lower()


def test_veto_identity_mismatch() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, uuid4(), memo.memo_id)

    result = evaluate_trade(ticket, snapshot)

    assert result.decision == RiskDecision.VETO
    assert "agent_id" in result.explanation


def test_veto_insufficient_cash() -> None:
    fund, desk, memo, snapshot = _book(cash=Decimal("0"))
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)

    result = evaluate_trade(ticket, snapshot)

    assert result.decision == RiskDecision.VETO
    assert result.resized_quantity is None


def test_veto_oversell() -> None:
    fund, desk, memo, snapshot = _book()
    snapshot = snapshot.model_copy(
        update={"positions": [_position(fund, desk, quantity=Decimal("5"))]}
    )
    ticket = _trade(
        fund.fund_id,
        desk.agent_id,
        memo.memo_id,
        side=TradeSide.SELL,
        quantity=Decimal("6"),
    )

    result = evaluate_trade(ticket, snapshot)

    assert result.decision == RiskDecision.VETO
    assert "exceeds" in result.explanation


def test_kill_switch_vetoes_buy_and_add() -> None:
    fund, desk, memo, snapshot = _book(daily_pnl_pct=Decimal("-3"))
    snapshot = snapshot.model_copy(update={"positions": [_position(fund, desk)]})
    buy = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    add = _lifecycle(
        fund,
        desk,
        action=LifecycleAction.ADD,
        quantity=Decimal("2"),
    )

    buy_result = evaluate_trade(buy, snapshot)
    add_result = evaluate_lifecycle(add, snapshot)

    assert buy_result.decision == RiskDecision.VETO
    assert add_result.decision == RiskDecision.VETO
    assert "kill-switch" in buy_result.explanation


def test_kill_switch_allows_risk_reducing_and_neutral_actions() -> None:
    fund, desk, memo, snapshot = _book(daily_pnl_pct=Decimal("-4"))
    snapshot = snapshot.model_copy(update={"positions": [_position(fund, desk)]})
    sell = _trade(
        fund.fund_id,
        desk.agent_id,
        memo.memo_id,
        side=TradeSide.SELL,
        quantity=Decimal("4"),
    )
    hold = _lifecycle(fund, desk, action=LifecycleAction.HOLD)
    trim = _lifecycle(fund, desk, action=LifecycleAction.TRIM, quantity=Decimal("3"))
    close = _lifecycle(fund, desk, action=LifecycleAction.CLOSE)
    adjust = _lifecycle(
        fund,
        desk,
        action=LifecycleAction.ADJUST_STOP,
        new_stop=Decimal("185"),
    )

    assert evaluate_trade(sell, snapshot).decision == RiskDecision.APPROVE
    assert evaluate_lifecycle(hold, snapshot).decision == RiskDecision.APPROVE
    assert evaluate_lifecycle(trim, snapshot).decision == RiskDecision.APPROVE
    assert evaluate_lifecycle(close, snapshot).decision == RiskDecision.APPROVE
    assert evaluate_lifecycle(adjust, snapshot).decision == RiskDecision.APPROVE


def test_resize_when_trade_notional_exceeds_cap() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(
        fund.fund_id,
        desk.agent_id,
        memo.memo_id,
        quantity=Decimal("200"),
    )

    result = evaluate_trade(ticket, snapshot)

    assert result.decision == RiskDecision.RESIZE
    assert result.resized_quantity == Decimal("25000") / Decimal("190")


def test_resize_when_desk_notional_exceeds_cap() -> None:
    fund = _fund(max_notional_per_trade=Decimal("100000"))
    desk = _desk(fund.fund_id)
    fund, desk, memo, snapshot = _book(
        fund=fund,
        desk=desk,
        cash=Decimal("200000"),
        nav=Decimal("200000"),
        positions=[],
    )
    snapshot = snapshot.model_copy(
        update={
            "positions": [
                _position(fund, desk, quantity=Decimal("250"), market_price=Decimal("190"))
            ]
        }
    )
    ticket = _trade(
        fund.fund_id,
        desk.agent_id,
        memo.memo_id,
        quantity=Decimal("20"),
    )

    result = evaluate_trade(ticket, snapshot)

    expected = (Decimal("50000") - Decimal("47500")) / Decimal("190")
    assert result.decision == RiskDecision.RESIZE
    assert result.resized_quantity == expected


def test_resize_when_gross_exposure_exceeds_cap() -> None:
    fund = _fund(
        max_notional_per_trade=Decimal("100000"),
        max_notional_per_desk=Decimal("200000"),
        max_gross_exposure=Decimal("1.0"),
        max_net_exposure=Decimal("1.0"),
    )
    desk = _desk(fund.fund_id)
    _, _, memo, snapshot = _book(
        fund=fund,
        desk=desk,
        cash=Decimal("200000"),
        nav=Decimal("100000"),
    )
    snapshot = snapshot.model_copy(
        update={
            "positions": [
                _position(fund, desk, quantity=Decimal("500"), market_price=Decimal("190"))
            ]
        }
    )
    ticket = _trade(
        fund.fund_id,
        desk.agent_id,
        memo.memo_id,
        quantity=Decimal("50"),
    )

    result = evaluate_trade(ticket, snapshot)

    expected = (Decimal("100000") - Decimal("95000")) / Decimal("190")
    assert result.decision == RiskDecision.RESIZE
    assert result.resized_quantity == expected


def test_resize_when_cash_is_binding() -> None:
    fund, desk, memo, snapshot = _book(cash=Decimal("1000"))
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)

    result = evaluate_trade(ticket, snapshot)

    assert result.decision == RiskDecision.RESIZE
    assert result.resized_quantity == Decimal("1000") / Decimal("190")


def test_veto_when_resize_would_be_zero() -> None:
    fund, desk, memo, snapshot = _book(cash=Decimal("0"))
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)

    result = evaluate_trade(ticket, snapshot)

    assert result.decision == RiskDecision.VETO
    assert result.resized_quantity is None


def test_lifecycle_add_trim_close_size_math() -> None:
    fund, desk, _, snapshot = _book()
    snapshot = snapshot.model_copy(update={"positions": [_position(fund, desk)]})
    add = _lifecycle(fund, desk, action=LifecycleAction.ADD, quantity=Decimal("5"))
    trim = _lifecycle(fund, desk, action=LifecycleAction.TRIM, quantity=Decimal("4"))
    close = _lifecycle(fund, desk, action=LifecycleAction.CLOSE)
    oversized_add = _lifecycle(
        fund,
        desk,
        action=LifecycleAction.ADD,
        quantity=Decimal("200"),
    )
    oversell_trim = _lifecycle(
        fund,
        desk,
        action=LifecycleAction.TRIM,
        quantity=Decimal("11"),
    )

    assert evaluate_lifecycle(add, snapshot).decision == RiskDecision.APPROVE
    assert evaluate_lifecycle(trim, snapshot).decision == RiskDecision.APPROVE
    assert evaluate_lifecycle(close, snapshot).decision == RiskDecision.APPROVE

    resized_add = evaluate_lifecycle(oversized_add, snapshot)
    assert resized_add.decision == RiskDecision.RESIZE
    assert resized_add.resized_quantity == Decimal("25000") / Decimal("190")
    assert evaluate_lifecycle(oversell_trim, snapshot).decision == RiskDecision.VETO


def test_hold_and_adjust_stop_require_open_position() -> None:
    fund, desk, _, snapshot = _book()
    hold = _lifecycle(fund, desk, action=LifecycleAction.HOLD)
    adjust = _lifecycle(
        fund,
        desk,
        action=LifecycleAction.ADJUST_STOP,
        new_stop=Decimal("185"),
    )

    assert evaluate_lifecycle(hold, snapshot).decision == RiskDecision.VETO
    assert evaluate_lifecycle(adjust, snapshot).decision == RiskDecision.VETO


def test_gross_and_net_exposure_after_proposed_trade() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    projected = apply_quantity_delta(
        snapshot.positions,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        ticker=ticket.ticker,
        quantity_delta=ticket.quantity,
        price=ticket.target_entry,
    )

    assert evaluate_trade(ticket, snapshot).decision == RiskDecision.APPROVE
    assert gross_exposure_ratio(projected, snapshot.nav) == Decimal("1900") / Decimal("100000")
    assert net_exposure_ratio(projected, snapshot.nav) == Decimal("1900") / Decimal("100000")

    short_book = [
        _position(fund, desk, ticker="AAPL", quantity=Decimal("10")),
        _position(
            fund,
            desk,
            ticker="MSFT",
            quantity=Decimal("-5"),
            avg_cost=Decimal("400"),
            market_price=Decimal("400"),
        ),
    ]
    assert gross_exposure_ratio(short_book, snapshot.nav) == Decimal("3900") / Decimal("100000")
    assert net_exposure_ratio(short_book, snapshot.nav) == Decimal("-100") / Decimal("100000")
