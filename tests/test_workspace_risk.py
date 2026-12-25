from decimal import Decimal

import pytest
from pydantic import ValidationError
from src.firm.workspace_risk import evaluate_lifecycle_workspace, evaluate_trade_workspace
from src.firm.workspace_snapshot import AccountSnapshot, OpenOrder, WorkspaceSnapshot
from src.schemas import (
    LifecycleAction,
    RiskDecision,
    TicketStatus,
    TradeSide,
)
from src.schemas.common import V1_OWNER_ID
from tests.test_risk_engine import _book, _lifecycle, _position
from tests.test_schemas import _desk, _fund, _memo, _trade


def _account(**overrides: object) -> AccountSnapshot:
    payload = {
        "owner_id": V1_OWNER_ID,
        "account_id": "paper-account",
        "cash": Decimal("100000"),
        "buying_power": Decimal("100000"),
        "open_orders": [],
    }
    payload.update(overrides)
    return AccountSnapshot.model_validate(payload)


def _workspace(**overrides: object) -> WorkspaceSnapshot:
    payload = {
        "owner_id": V1_OWNER_ID,
        "account": _account(),
        "trade_tickets": [],
        "lifecycle_tickets": [],
        "marks": {"AAPL": Decimal("190")},
    }
    payload.update(overrides)
    return WorkspaceSnapshot.model_validate(payload)


def _open_order(**overrides: object) -> OpenOrder:
    payload = {
        "owner_id": V1_OWNER_ID,
        "ticker": "AAPL",
        "side": TradeSide.BUY,
        "quantity": Decimal("10"),
        "price": Decimal("190"),
    }
    payload.update(overrides)
    return OpenOrder.model_validate(payload)


def test_approve_when_fund_and_workspace_limits_pass() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)

    result = evaluate_trade_workspace(ticket, snapshot, _workspace())

    assert result.decision == RiskDecision.APPROVE
    assert result.resized_quantity is None


def test_fund_veto_short_circuits_workspace_conflict() -> None:
    fund, desk, memo, snapshot = _book(cash=Decimal("0"))
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    pending_sell = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        side=TradeSide.SELL,
        status=TicketStatus.PENDING_PM,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(trade_tickets=[pending_sell]),
    )

    assert result.decision == RiskDecision.VETO
    assert "fund limits" in result.explanation
    assert "opposite-side" not in result.explanation


def test_veto_opposite_side_trade_across_funds() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    pending_sell = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        side=TradeSide.SELL,
        status=TicketStatus.PENDING_PM,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(trade_tickets=[pending_sell]),
    )

    assert result.decision == RiskDecision.VETO
    assert "opposite-side" in result.explanation


def test_veto_opposite_side_desks_on_the_same_fund() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_desk = _desk(fund.fund_id, name="Second Desk")
    other_memo = _memo(fund.fund_id, other_desk.agent_id)
    pending_sell = _trade(
        fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        side=TradeSide.SELL,
        status=TicketStatus.APPROVED,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(trade_tickets=[pending_sell]),
    )

    assert result.decision == RiskDecision.VETO
    assert "opposite-side" in result.explanation


def test_same_side_buys_are_allowed_when_buying_power_covers_them() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    pending_buy = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        status=TicketStatus.PENDING_PM,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(trade_tickets=[pending_buy]),
    )

    assert result.decision == RiskDecision.APPROVE


def test_resize_when_same_side_buys_exceed_shared_buying_power() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    pending_buy = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        status=TicketStatus.APPROVED,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(
            account=_account(buying_power=Decimal("3000")),
            trade_tickets=[pending_buy],
        ),
    )

    assert result.decision == RiskDecision.RESIZE
    assert result.resized_quantity == Decimal("1100") / Decimal("190")


def test_veto_when_shared_buying_power_is_exhausted() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    pending_buy = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        quantity=Decimal("20"),
        status=TicketStatus.PENDING_RISK,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(
            account=_account(buying_power=Decimal("3800")),
            trade_tickets=[pending_buy],
        ),
    )

    assert result.decision == RiskDecision.VETO
    assert "buying power" in result.explanation


@pytest.mark.parametrize(
    "status",
    [TicketStatus.PENDING_RISK, TicketStatus.PENDING_PM, TicketStatus.APPROVED],
)
def test_in_flight_statuses_reserve_buying_power(status: TicketStatus) -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    reserved = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        status=status,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(
            account=_account(buying_power=Decimal("2000")),
            trade_tickets=[reserved],
        ),
    )

    assert result.decision == RiskDecision.RESIZE
    assert result.resized_quantity == Decimal("100") / Decimal("190")


@pytest.mark.parametrize(
    "status",
    [
        TicketStatus.REJECTED,
        TicketStatus.SNOOZED,
        TicketStatus.CANCELLED,
        TicketStatus.EXECUTED,
    ],
)
def test_inactive_statuses_do_not_reserve_buying_power(status: TicketStatus) -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    inactive = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        status=status,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(
            account=_account(buying_power=Decimal("2000")),
            trade_tickets=[inactive],
        ),
    )

    assert result.decision == RiskDecision.APPROVE


def test_open_buy_orders_reserve_buying_power() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(
            account=_account(
                buying_power=Decimal("2500"),
                open_orders=[_open_order()],
            )
        ),
    )

    assert result.decision == RiskDecision.RESIZE
    assert result.resized_quantity == Decimal("600") / Decimal("190")


def test_pending_sells_do_not_free_buying_power() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    pending_sell = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        ticker="MSFT",
        side=TradeSide.SELL,
        status=TicketStatus.PENDING_PM,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(
            account=_account(buying_power=Decimal("0")),
            trade_tickets=[pending_sell],
        ),
    )

    assert result.decision == RiskDecision.VETO
    assert "buying power" in result.explanation


def test_open_opposite_side_order_is_a_conflict() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(account=_account(open_orders=[_open_order(side=TradeSide.SELL)])),
    )

    assert result.decision == RiskDecision.VETO
    assert "opposite-side" in result.explanation


def test_current_ticket_does_not_conflict_with_itself() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(
        fund.fund_id,
        desk.agent_id,
        memo.memo_id,
        status=TicketStatus.PENDING_RISK,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(trade_tickets=[ticket]),
    )

    assert result.decision == RiskDecision.APPROVE


def test_ticker_conflict_is_case_insensitive() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id, ticker="aapl")
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    pending_sell = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        ticker="AAPL",
        side=TradeSide.SELL,
        status=TicketStatus.PENDING_PM,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(trade_tickets=[pending_sell]),
    )

    assert result.decision == RiskDecision.VETO
    assert "opposite-side" in result.explanation


def test_fund_resize_then_tighter_workspace_resize() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(
        fund.fund_id,
        desk.agent_id,
        memo.memo_id,
        quantity=Decimal("200"),
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(account=_account(buying_power=Decimal("1000"))),
    )

    assert result.decision == RiskDecision.RESIZE
    assert result.resized_quantity == Decimal("1000") / Decimal("190")
    assert "buying power" in result.explanation


def test_fund_resize_survives_when_workspace_buying_power_is_looser() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(
        fund.fund_id,
        desk.agent_id,
        memo.memo_id,
        quantity=Decimal("200"),
    )

    result = evaluate_trade_workspace(ticket, snapshot, _workspace())

    assert result.decision == RiskDecision.RESIZE
    assert result.resized_quantity == Decimal("25000") / Decimal("190")
    assert "fund" in result.explanation


def test_hold_ignores_opposite_side_conflict_and_buying_power() -> None:
    fund, desk, _, snapshot = _book()
    snapshot = snapshot.model_copy(update={"positions": [_position(fund, desk)]})
    hold = _lifecycle(fund, desk, action=LifecycleAction.HOLD)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    pending_sell = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        side=TradeSide.SELL,
        status=TicketStatus.PENDING_PM,
    )

    result = evaluate_lifecycle_workspace(
        hold,
        snapshot,
        _workspace(
            account=_account(buying_power=Decimal("0")),
            trade_tickets=[pending_sell],
        ),
    )

    assert result.decision == RiskDecision.APPROVE


def test_lifecycle_add_and_trim_follow_buy_and_sell_rules() -> None:
    fund, desk, _, snapshot = _book()
    snapshot = snapshot.model_copy(update={"positions": [_position(fund, desk)]})
    add = _lifecycle(fund, desk, action=LifecycleAction.ADD, quantity=Decimal("5"))
    trim = _lifecycle(fund, desk, action=LifecycleAction.TRIM, quantity=Decimal("4"))
    close = _lifecycle(fund, desk, action=LifecycleAction.CLOSE)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    pending_sell = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        side=TradeSide.SELL,
        status=TicketStatus.PENDING_PM,
    )
    pending_buy = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        status=TicketStatus.PENDING_PM,
    )

    assert (
        evaluate_lifecycle_workspace(add, snapshot, _workspace()).decision == RiskDecision.APPROVE
    )
    assert (
        evaluate_lifecycle_workspace(trim, snapshot, _workspace()).decision == RiskDecision.APPROVE
    )
    assert (
        evaluate_lifecycle_workspace(close, snapshot, _workspace()).decision == RiskDecision.APPROVE
    )
    assert (
        evaluate_lifecycle_workspace(
            add,
            snapshot,
            _workspace(trade_tickets=[pending_sell]),
        ).decision
        == RiskDecision.VETO
    )
    assert (
        evaluate_lifecycle_workspace(
            trim,
            snapshot,
            _workspace(trade_tickets=[pending_buy]),
        ).decision
        == RiskDecision.VETO
    )


def test_in_flight_add_reserves_buying_power() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    reserved_add = _lifecycle(
        other_fund,
        other_desk,
        action=LifecycleAction.ADD,
        quantity=Decimal("5"),
        status=TicketStatus.PENDING_PM,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(
            account=_account(buying_power=Decimal("2000")),
            lifecycle_tickets=[reserved_add],
        ),
    )

    assert result.decision == RiskDecision.RESIZE
    assert result.resized_quantity == Decimal("1050") / Decimal("190")


def test_owner_mismatch_vetoes() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(owner_id="other-owner", account=_account(owner_id="other-owner")),
    )

    assert result.decision == RiskDecision.VETO
    assert "owner_id" in result.explanation


def test_workspace_ticket_owner_mismatch_vetoes() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    foreign = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        owner_id="other-owner",
        status=TicketStatus.PENDING_PM,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(trade_tickets=[foreign]),
    )

    assert result.decision == RiskDecision.VETO
    assert "owner" in result.explanation


def test_executed_opposite_side_ticket_is_not_a_conflict() -> None:
    fund, desk, memo, snapshot = _book()
    ticket = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    other_fund = _fund(name="Other Fund")
    other_desk = _desk(other_fund.fund_id)
    other_memo = _memo(other_fund.fund_id, other_desk.agent_id)
    filled_sell = _trade(
        other_fund.fund_id,
        other_desk.agent_id,
        other_memo.memo_id,
        side=TradeSide.SELL,
        status=TicketStatus.EXECUTED,
    )

    result = evaluate_trade_workspace(
        ticket,
        snapshot,
        _workspace(trade_tickets=[filled_sell]),
    )

    assert result.decision == RiskDecision.APPROVE


def test_account_snapshot_requires_cash_buying_power_and_open_orders() -> None:
    with pytest.raises(ValidationError):
        AccountSnapshot.model_validate(
            {
                "owner_id": V1_OWNER_ID,
                "account_id": "paper-account",
                "buying_power": Decimal("1000"),
                "open_orders": [],
            }
        )
    with pytest.raises(ValidationError):
        AccountSnapshot.model_validate(
            {
                "owner_id": V1_OWNER_ID,
                "account_id": "paper-account",
                "cash": Decimal("1000"),
                "open_orders": [],
            }
        )
    with pytest.raises(ValidationError):
        AccountSnapshot.model_validate(
            {
                "owner_id": V1_OWNER_ID,
                "account_id": "paper-account",
                "cash": Decimal("1000"),
                "buying_power": Decimal("1000"),
            }
        )
