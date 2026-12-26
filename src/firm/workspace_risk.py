from decimal import Decimal
from uuid import UUID

from src.firm.exposure import ZERO, find_mark, find_position
from src.firm.risk_engine import evaluate_lifecycle, evaluate_trade
from src.firm.snapshot import RiskSnapshot
from src.firm.workspace_snapshot import OpenOrder, WorkspaceSnapshot, normalize_ticker
from src.schemas.tickets import (
    LifecycleAction,
    LifecycleTicket,
    RiskCheckResult,
    RiskDecision,
    TicketStatus,
    TradeSide,
    TradeTicket,
)

IN_FLIGHT_STATUSES = frozenset(
    {
        TicketStatus.PENDING_RISK,
        TicketStatus.PENDING_PM,
        TicketStatus.APPROVED,
    }
)


def evaluate_trade_workspace(
    ticket: TradeTicket,
    fund_snapshot: RiskSnapshot,
    workspace: WorkspaceSnapshot,
) -> RiskCheckResult:
    fund_result = evaluate_trade(ticket, fund_snapshot)
    if fund_result.decision == RiskDecision.VETO:
        return fund_result

    quantity = (
        fund_result.resized_quantity
        if fund_result.decision == RiskDecision.RESIZE
        else ticket.quantity
    )
    assert quantity is not None
    workspace_result = _evaluate_working_order(
        workspace,
        fund_snapshot,
        owner_id=ticket.owner_id,
        fund_id=ticket.fund_id,
        ticket_id=ticket.ticket_id,
        ticker=ticket.ticker,
        side=ticket.side,
        quantity=quantity,
        price=ticket.target_entry,
    )
    return _combine_results(fund_result, workspace_result)


def evaluate_lifecycle_workspace(
    ticket: LifecycleTicket,
    fund_snapshot: RiskSnapshot,
    workspace: WorkspaceSnapshot,
) -> RiskCheckResult:
    fund_result = evaluate_lifecycle(ticket, fund_snapshot)
    if fund_result.decision == RiskDecision.VETO:
        return fund_result

    side = _lifecycle_side(ticket.action)
    if side is None:
        workspace_result = _evaluate_scope_only(
            workspace,
            fund_snapshot,
            owner_id=ticket.owner_id,
            fund_id=ticket.fund_id,
        )
        if workspace_result.decision == RiskDecision.VETO:
            return workspace_result
        return fund_result

    quantity = _lifecycle_quantity(ticket, fund_snapshot, fund_result)
    if quantity is None:
        return _veto("lifecycle action requires a sized quantity for the workspace check")
    price = _lifecycle_price(ticket, fund_snapshot, workspace)
    if price is None:
        return _veto(f"{ticket.action} requires a marked price for the workspace check")

    workspace_result = _evaluate_working_order(
        workspace,
        fund_snapshot,
        owner_id=ticket.owner_id,
        fund_id=ticket.fund_id,
        ticket_id=ticket.ticket_id,
        ticker=ticket.ticker,
        side=side,
        quantity=quantity,
        price=price,
    )
    return _combine_results(fund_result, workspace_result)


def _evaluate_scope_only(
    workspace: WorkspaceSnapshot,
    fund_snapshot: RiskSnapshot,
    *,
    owner_id: str,
    fund_id: UUID,
) -> RiskCheckResult:
    scope = _scope_veto(
        workspace,
        fund_snapshot,
        owner_id=owner_id,
        fund_id=fund_id,
    )
    if scope is not None:
        return scope
    return _approve("size-neutral action fits shared-account workspace scope")


def _evaluate_working_order(
    workspace: WorkspaceSnapshot,
    fund_snapshot: RiskSnapshot,
    *,
    owner_id: str,
    fund_id: UUID,
    ticket_id: UUID,
    ticker: str,
    side: TradeSide,
    quantity: Decimal,
    price: Decimal,
) -> RiskCheckResult:
    scope = _scope_veto(
        workspace,
        fund_snapshot,
        owner_id=owner_id,
        fund_id=fund_id,
    )
    if scope is not None:
        return scope

    normalized = normalize_ticker(ticker)
    conflict = _conflict_veto(workspace, ticket_id=ticket_id, ticker=normalized, side=side)
    if conflict is not None:
        return conflict

    if side == TradeSide.SELL:
        return _approve("sell has no opposite-side conflict on the shared account")

    reserved = _reserved_buy_notional(workspace, fund_snapshot, ticket_id=ticket_id)
    if reserved is None:
        return _veto("in-flight ADD requires a mark to reserve shared buying power")

    available = workspace.account.buying_power - reserved
    if available <= ZERO or price <= ZERO:
        return _veto("buy exceeds shared account buying power")

    max_quantity = available / price
    if max_quantity <= ZERO:
        return _veto("buy exceeds shared account buying power")
    if quantity > max_quantity:
        return _resize(
            max_quantity,
            "buy quantity resized to remaining shared buying power",
        )
    return _approve("buy fits shared buying power and has no opposite-side conflict")


def _scope_veto(
    workspace: WorkspaceSnapshot,
    fund_snapshot: RiskSnapshot,
    *,
    owner_id: str,
    fund_id: UUID,
) -> RiskCheckResult | None:
    if owner_id != workspace.owner_id:
        return _veto("ticket owner_id must match the workspace")
    if workspace.account.owner_id != workspace.owner_id:
        return _veto("account snapshot owner_id must match the workspace")
    if fund_snapshot.fund.owner_id != owner_id or fund_snapshot.desk.owner_id != owner_id:
        return _veto("fund snapshot owner_id must match the ticket")
    if fund_snapshot.fund.fund_id != fund_id or fund_snapshot.desk.fund_id != fund_id:
        return _veto("fund snapshot fund_id must match the ticket")
    for trade in workspace.trade_tickets:
        if trade.owner_id != workspace.owner_id:
            return _veto("workspace trade tickets must belong to the workspace owner")
    for lifecycle in workspace.lifecycle_tickets:
        if lifecycle.owner_id != workspace.owner_id:
            return _veto("workspace lifecycle tickets must belong to the workspace owner")
    for order in workspace.account.open_orders:
        if order.owner_id != workspace.owner_id:
            return _veto("open orders must belong to the workspace owner")
    return None


def _conflict_veto(
    workspace: WorkspaceSnapshot,
    *,
    ticket_id: UUID,
    ticker: str,
    side: TradeSide,
) -> RiskCheckResult | None:
    opposite = TradeSide.SELL if side == TradeSide.BUY else TradeSide.BUY
    for trade in workspace.trade_tickets:
        if trade.ticket_id == ticket_id or trade.status not in IN_FLIGHT_STATUSES:
            continue
        if normalize_ticker(trade.ticker) == ticker and trade.side == opposite:
            return _veto(
                f"opposite-side {ticker} activity is already in flight on the shared account"
            )
    for lifecycle in workspace.lifecycle_tickets:
        if lifecycle.ticket_id == ticket_id or lifecycle.status not in IN_FLIGHT_STATUSES:
            continue
        lifecycle_side = _lifecycle_side(lifecycle.action)
        if lifecycle_side is None:
            continue
        if normalize_ticker(lifecycle.ticker) == ticker and lifecycle_side == opposite:
            return _veto(
                f"opposite-side {ticker} activity is already in flight on the shared account"
            )
    for order in workspace.account.open_orders:
        if normalize_ticker(order.ticker) != ticker or order.side != opposite:
            continue
        if _is_protective_reduce(workspace, order):
            continue
        return _veto(f"opposite-side {ticker} activity is already working on the shared account")
    return None


def _is_protective_reduce(workspace: WorkspaceSnapshot, order: OpenOrder) -> bool:
    """A sell that does not exceed the workspace long is a protective exit, not a wash."""
    if order.side != TradeSide.SELL:
        return False
    held = ZERO
    ticker = normalize_ticker(order.ticker)
    for position in workspace.positions:
        if normalize_ticker(position.ticker) == ticker:
            held += position.quantity
    return held >= order.quantity


def _reserved_buy_notional(
    workspace: WorkspaceSnapshot,
    fund_snapshot: RiskSnapshot,
    *,
    ticket_id: UUID,
) -> Decimal | None:
    reserved = ZERO
    for trade in workspace.trade_tickets:
        if trade.ticket_id == ticket_id or trade.status not in IN_FLIGHT_STATUSES:
            continue
        if trade.side == TradeSide.BUY:
            reserved += trade.quantity * trade.target_entry
    for lifecycle in workspace.lifecycle_tickets:
        if lifecycle.ticket_id == ticket_id or lifecycle.status not in IN_FLIGHT_STATUSES:
            continue
        if lifecycle.action != LifecycleAction.ADD:
            continue
        if lifecycle.quantity is None:
            return None
        price = _mark_price(workspace, fund_snapshot, lifecycle.ticker, lifecycle.fund_id)
        if price is None:
            return None
        reserved += lifecycle.quantity * price
    for order in workspace.account.open_orders:
        if order.side == TradeSide.BUY:
            reserved += order.quantity * order.price
    return reserved


def _lifecycle_side(action: LifecycleAction) -> TradeSide | None:
    if action == LifecycleAction.ADD:
        return TradeSide.BUY
    if action in {LifecycleAction.TRIM, LifecycleAction.CLOSE}:
        return TradeSide.SELL
    return None


def _lifecycle_quantity(
    ticket: LifecycleTicket,
    fund_snapshot: RiskSnapshot,
    fund_result: RiskCheckResult,
) -> Decimal | None:
    if fund_result.decision == RiskDecision.RESIZE:
        return fund_result.resized_quantity
    if ticket.action == LifecycleAction.CLOSE:
        position = find_position(
            fund_snapshot.positions,
            fund_id=ticket.fund_id,
            agent_id=ticket.agent_id,
            ticker=ticket.ticker,
        )
        if position is None:
            return None
        return position.quantity
    return ticket.quantity


def _lifecycle_price(
    ticket: LifecycleTicket,
    fund_snapshot: RiskSnapshot,
    workspace: WorkspaceSnapshot,
) -> Decimal | None:
    return _mark_price(workspace, fund_snapshot, ticket.ticker, ticket.fund_id)


def _mark_price(
    workspace: WorkspaceSnapshot,
    fund_snapshot: RiskSnapshot,
    ticker: str,
    fund_id: UUID,
) -> Decimal | None:
    normalized = normalize_ticker(ticker)
    marked = workspace.marks.get(normalized)
    if marked is not None and marked > ZERO:
        return marked
    return find_mark(
        fund_snapshot.positions,
        fund_id=fund_id,
        ticker=ticker,
    ) or find_mark(
        fund_snapshot.positions,
        fund_id=fund_id,
        ticker=normalized,
    )


def _combine_results(
    fund_result: RiskCheckResult,
    workspace_result: RiskCheckResult,
) -> RiskCheckResult:
    if workspace_result.decision == RiskDecision.VETO:
        return workspace_result
    if workspace_result.decision == RiskDecision.RESIZE:
        return workspace_result
    if fund_result.decision == RiskDecision.RESIZE:
        return fund_result
    return _approve("ticket fits fund limits and shared-account workspace limits")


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
