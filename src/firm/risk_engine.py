from decimal import Decimal
from uuid import UUID

from src.firm.exposure import (
    ZERO,
    apply_quantity_delta,
    desk_notional,
    find_mark,
    find_position,
    gross_exposure_ratio,
    gross_notional,
    net_exposure_ratio,
    net_notional,
)
from src.firm.snapshot import RiskSnapshot
from src.schemas.portfolio import Position
from src.schemas.tickets import (
    LifecycleAction,
    LifecycleTicket,
    RiskCheckResult,
    RiskDecision,
    TradeSide,
    TradeTicket,
)


def evaluate_trade(ticket: TradeTicket, snapshot: RiskSnapshot) -> RiskCheckResult:
    identity = _identity_veto(
        snapshot,
        fund_id=ticket.fund_id,
        owner_id=ticket.owner_id,
        agent_id=ticket.agent_id,
    )
    if identity is not None:
        return identity

    asset = _asset_class_veto(snapshot)
    if asset is not None:
        return asset

    book = _book_veto(snapshot)
    if book is not None:
        return book

    increasing = ticket.side == TradeSide.BUY
    kill = _kill_switch_veto(snapshot, risk_increasing=increasing)
    if kill is not None:
        return kill

    price = ticket.target_entry
    if ticket.side == TradeSide.BUY:
        return _evaluate_increase(
            snapshot,
            ticker=ticket.ticker,
            quantity=ticket.quantity,
            price=price,
            action_label="buy",
        )
    return _evaluate_reduce(
        snapshot,
        ticker=ticket.ticker,
        quantity=ticket.quantity,
        price=price,
        action_label="sell",
        require_full_close=False,
    )


def evaluate_lifecycle(ticket: LifecycleTicket, snapshot: RiskSnapshot) -> RiskCheckResult:
    identity = _identity_veto(
        snapshot,
        fund_id=ticket.fund_id,
        owner_id=ticket.owner_id,
        agent_id=ticket.agent_id,
    )
    if identity is not None:
        return identity

    asset = _asset_class_veto(snapshot)
    if asset is not None:
        return asset

    book = _book_veto(snapshot)
    if book is not None:
        return book

    if ticket.action == LifecycleAction.HOLD:
        return _evaluate_hold(ticket, snapshot)
    if ticket.action == LifecycleAction.ADJUST_STOP:
        return _evaluate_adjust_stop(ticket, snapshot)
    if ticket.action == LifecycleAction.ADD:
        kill = _kill_switch_veto(snapshot, risk_increasing=True)
        if kill is not None:
            return kill
        price = find_mark(
            snapshot.positions,
            fund_id=ticket.fund_id,
            ticker=ticket.ticker,
            agent_id=ticket.agent_id,
        )
        if price is None:
            return _veto("ADD requires a marked position price for the ticker")
        assert ticket.quantity is not None
        return _evaluate_increase(
            snapshot,
            ticker=ticket.ticker,
            quantity=ticket.quantity,
            price=price,
            action_label="add",
        )

    kill = _kill_switch_veto(snapshot, risk_increasing=False)
    if kill is not None:
        return kill

    position = _open_long(snapshot, ticket.agent_id, ticket.ticker)
    if position is None:
        return _veto(f"{ticket.action} requires an open long position")
    price = find_mark(
        snapshot.positions,
        fund_id=ticket.fund_id,
        ticker=ticket.ticker,
        agent_id=ticket.agent_id,
    )
    if price is None:
        return _veto(f"{ticket.action} requires a marked position price")

    if ticket.action == LifecycleAction.CLOSE:
        quantity = position.quantity
        return _evaluate_reduce(
            snapshot,
            ticker=ticket.ticker,
            quantity=quantity,
            price=price,
            action_label="close",
            require_full_close=True,
        )

    assert ticket.quantity is not None
    return _evaluate_reduce(
        snapshot,
        ticker=ticket.ticker,
        quantity=ticket.quantity,
        price=price,
        action_label="trim",
        require_full_close=False,
    )


def _evaluate_hold(ticket: LifecycleTicket, snapshot: RiskSnapshot) -> RiskCheckResult:
    if _open_long(snapshot, ticket.agent_id, ticket.ticker) is None:
        return _veto("HOLD requires an open long position")
    return _approve("HOLD does not change size and the position is open")


def _evaluate_adjust_stop(ticket: LifecycleTicket, snapshot: RiskSnapshot) -> RiskCheckResult:
    if _open_long(snapshot, ticket.agent_id, ticket.ticker) is None:
        return _veto("ADJUST_STOP requires an open long position")
    return _approve("ADJUST_STOP does not change size and the position is open")


def _evaluate_increase(
    snapshot: RiskSnapshot,
    *,
    ticker: str,
    quantity: Decimal,
    price: Decimal,
    action_label: str,
) -> RiskCheckResult:
    max_quantity = _max_increase_quantity(snapshot, price)
    return _size_result(
        proposed=quantity,
        max_quantity=max_quantity,
        approve_explanation=f"{action_label} fits fund notional, desk, exposure, and cash limits",
        resize_explanation=(
            f"{action_label} quantity resized to the largest size inside fund limits"
        ),
        veto_explanation=f"{action_label} cannot be sized inside fund limits",
        snapshot=snapshot,
        ticker=ticker,
        price=price,
        quantity_delta_sign=Decimal("1"),
    )


def _evaluate_reduce(
    snapshot: RiskSnapshot,
    *,
    ticker: str,
    quantity: Decimal,
    price: Decimal,
    action_label: str,
    require_full_close: bool,
) -> RiskCheckResult:
    position = _open_long(snapshot, snapshot.desk.agent_id, ticker)
    if position is None:
        return _veto(f"{action_label} requires an open long position")
    if quantity > position.quantity:
        return _veto(f"{action_label} quantity exceeds the open long position")
    if require_full_close and quantity != position.quantity:
        return _veto("CLOSE must flatten the open long position")

    max_quantity = min(position.quantity, snapshot.fund.max_notional_per_trade / price)
    if require_full_close and max_quantity < position.quantity:
        if max_quantity <= ZERO:
            return _veto("close cannot be sized inside the per-trade notional cap")
        return _resize(
            max_quantity,
            "close quantity resized to the per-trade notional cap",
        )
    return _size_result(
        proposed=quantity,
        max_quantity=max_quantity,
        approve_explanation=f"{action_label} fits position size and the per-trade notional cap",
        resize_explanation=(
            f"{action_label} quantity resized to the largest size inside the per-trade notional cap"
        ),
        veto_explanation=f"{action_label} cannot be sized inside fund limits",
        snapshot=snapshot,
        ticker=ticker,
        price=price,
        quantity_delta_sign=Decimal("-1"),
        check_projected_limits=False,
    )


def _size_result(
    *,
    proposed: Decimal,
    max_quantity: Decimal,
    approve_explanation: str,
    resize_explanation: str,
    veto_explanation: str,
    snapshot: RiskSnapshot,
    ticker: str,
    price: Decimal,
    quantity_delta_sign: Decimal,
    check_projected_limits: bool = True,
) -> RiskCheckResult:
    if max_quantity <= ZERO:
        return _veto(veto_explanation)
    sized = proposed if proposed <= max_quantity else max_quantity
    if check_projected_limits:
        projected = apply_quantity_delta(
            snapshot.positions,
            fund_id=snapshot.fund.fund_id,
            owner_id=snapshot.fund.owner_id,
            agent_id=snapshot.desk.agent_id,
            ticker=ticker,
            quantity_delta=quantity_delta_sign * sized,
            price=price,
        )
        limit_veto = _projected_limit_veto(snapshot, projected)
        if limit_veto is not None:
            return limit_veto
    if sized < proposed:
        return _resize(sized, resize_explanation)
    return _approve(approve_explanation)


def _max_increase_quantity(snapshot: RiskSnapshot, price: Decimal) -> Decimal:
    fund = snapshot.fund
    desk_room = fund.max_notional_per_desk - desk_notional(
        snapshot.positions, snapshot.desk.agent_id
    )
    gross_room = fund.max_gross_exposure * snapshot.nav - gross_notional(snapshot.positions)
    net_room = fund.max_net_exposure * snapshot.nav - net_notional(snapshot.positions)
    caps = [
        fund.max_notional_per_trade / price,
        desk_room / price,
        snapshot.cash / price,
        gross_room / price,
        net_room / price,
    ]
    return max(ZERO, min(caps))


def _projected_limit_veto(
    snapshot: RiskSnapshot, projected: list[Position]
) -> RiskCheckResult | None:
    fund = snapshot.fund
    if gross_exposure_ratio(projected, snapshot.nav) > fund.max_gross_exposure:
        return _veto("post-trade gross exposure exceeds the fund cap")
    if net_exposure_ratio(projected, snapshot.nav) > fund.max_net_exposure:
        return _veto("post-trade net exposure exceeds the fund cap")
    if desk_notional(projected, snapshot.desk.agent_id) > fund.max_notional_per_desk:
        return _veto("post-trade desk notional exceeds the fund cap")
    return None


def _identity_veto(
    snapshot: RiskSnapshot,
    *,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
) -> RiskCheckResult | None:
    fund = snapshot.fund
    desk = snapshot.desk
    if fund_id != fund.fund_id or desk.fund_id != fund.fund_id:
        return _veto("ticket, desk, and fund_id must match")
    if owner_id != fund.owner_id or desk.owner_id != fund.owner_id:
        return _veto("ticket, desk, and owner_id must match")
    if agent_id != desk.agent_id:
        return _veto("ticket agent_id must match the desk")
    for position in snapshot.positions:
        if position.fund_id != fund.fund_id or position.owner_id != fund.owner_id:
            return _veto("snapshot positions must belong to the fund")
    return None


def _asset_class_veto(snapshot: RiskSnapshot) -> RiskCheckResult | None:
    if snapshot.desk.asset_category not in snapshot.fund.allowed_asset_classes:
        return _veto("desk asset category is not in the fund allowed asset classes")
    return None


def _book_veto(snapshot: RiskSnapshot) -> RiskCheckResult | None:
    if snapshot.nav <= ZERO:
        return _veto("NAV must be positive to evaluate exposure limits")
    return None


def _kill_switch_veto(snapshot: RiskSnapshot, *, risk_increasing: bool) -> RiskCheckResult | None:
    threshold = -snapshot.fund.daily_drawdown_kill_switch_pct
    if snapshot.daily_pnl_pct <= threshold and risk_increasing:
        return _veto("daily drawdown kill-switch blocks risk-increasing actions")
    return None


def _open_long(snapshot: RiskSnapshot, agent_id: UUID, ticker: str) -> Position | None:
    position = find_position(
        snapshot.positions,
        fund_id=snapshot.fund.fund_id,
        agent_id=agent_id,
        ticker=ticker,
    )
    if position is None or position.quantity <= ZERO:
        return None
    return position


def _approve(explanation: str) -> RiskCheckResult:
    return RiskCheckResult(decision=RiskDecision.APPROVE, explanation=explanation)


def _veto(explanation: str) -> RiskCheckResult:
    return RiskCheckResult(decision=RiskDecision.VETO, explanation=explanation)


def _resize(quantity: Decimal, explanation: str) -> RiskCheckResult:
    return RiskCheckResult(
        decision=RiskDecision.RESIZE,
        explanation=explanation,
        resized_quantity=quantity,
    )
