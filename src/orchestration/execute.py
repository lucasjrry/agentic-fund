from decimal import Decimal
from uuid import UUID

from src.execution.errors import ExecutionError
from src.execution.models import BrokerOrder, BrokerOrderStatus, OrderRequest, OrderType
from src.execution.protocol import BrokerAdapter
from src.firm.workspace_risk import evaluate_lifecycle_workspace, evaluate_trade_workspace
from src.firm.workspace_snapshot import AccountSnapshot
from src.memory.errors import StoreError
from src.memory.feedback import record_closed_trade
from src.memory.ledger import realized_pnl
from src.memory.snapshot import build_risk_snapshot
from src.memory.store import SqliteStore
from src.memory.workspace_snapshot import build_workspace_snapshot
from src.orchestration.models import CheckpointState, TicketCheckpoint
from src.schemas.ledger import LedgerEvent, LedgerEventType
from src.schemas.portfolio import TradeOutcome
from src.schemas.tickets import (
    LifecycleAction,
    LifecycleTicket,
    RiskDecision,
    TicketStatus,
    TradeSide,
    TradeTicket,
)

ZERO = Decimal("0")


def client_order_id_for(ticket_id: UUID) -> str:
    return ticket_id.hex[:48]


def execute_approved_ticket(
    store: SqliteStore,
    broker: BrokerAdapter,
    ticket: TradeTicket | LifecycleTicket,
    *,
    account_id: str,
    user_id: str,
    marks: dict[str, Decimal],
    daily_pnl_pct: Decimal = ZERO,
) -> TradeTicket | LifecycleTicket:
    if ticket.status == TicketStatus.EXECUTED:
        return ticket
    if ticket.status != TicketStatus.APPROVED:
        raise StoreError("execute_order requires an approved ticket")
    checkpoint = store.get_checkpoint(ticket.ticket_id, ticket.fund_id, ticket.owner_id)
    if checkpoint is not None and checkpoint.state == CheckpointState.FILLED:
        return _mark_executed(store, ticket, checkpoint.detail)
    account = broker.get_account_snapshot(account_id=account_id, user_id=user_id)
    _recheck_risk(store, ticket, account, marks, daily_pnl_pct)

    if isinstance(ticket, LifecycleTicket) and ticket.action == LifecycleAction.HOLD:
        return _mark_executed(store, ticket, "HOLD logged without a broker order")

    if isinstance(ticket, LifecycleTicket) and ticket.action == LifecycleAction.ADJUST_STOP:
        order = _replace_stop(store, broker, ticket, account_id, user_id)
        _save_checkpoint(
            store,
            ticket,
            CheckpointState.SUBMITTED,
            "stop replaced",
            client_order_id_for(ticket.ticket_id),
            order.order_id,
        )
        return _mark_executed(store, ticket, "ADJUST_STOP replaced the working stop")

    request = _order_request(ticket, account_id=account_id, user_id=user_id, store=store)
    order = broker.submit_order(request)
    _save_checkpoint(
        store,
        ticket,
        CheckpointState.SUBMITTED,
        f"submitted {order.status}",
        request.client_order_id,
        order.order_id,
    )
    if order.status == BrokerOrderStatus.FILLED:
        return _post_fill_and_execute(store, ticket, order)
    return ticket


def sync_fills(
    store: SqliteStore,
    broker: BrokerAdapter,
    *,
    fund_id: UUID,
    owner_id: str,
    account_id: str,
    user_id: str,
) -> list[TradeTicket | LifecycleTicket]:
    updated: list[TradeTicket | LifecycleTicket] = []
    for checkpoint in store.list_checkpoints(fund_id, owner_id):
        if checkpoint.state != CheckpointState.SUBMITTED or checkpoint.client_order_id is None:
            continue
        ticket = _load_ticket(store, fund_id, owner_id, checkpoint.ticket_id)
        if ticket.status == TicketStatus.EXECUTED:
            continue
        order = broker.get_order_by_client_id(
            account_id=account_id,
            user_id=user_id,
            client_order_id=checkpoint.client_order_id,
        )
        if order.status == BrokerOrderStatus.FILLED:
            updated.append(_post_fill_and_execute(store, ticket, order))
    return updated


def _recheck_risk(
    store: SqliteStore,
    ticket: TradeTicket | LifecycleTicket,
    account: AccountSnapshot,
    marks: dict[str, Decimal],
    daily_pnl_pct: Decimal,
) -> None:
    snapshot = build_risk_snapshot(
        store,
        fund_id=ticket.fund_id,
        owner_id=ticket.owner_id,
        agent_id=ticket.agent_id,
        marks=marks,
        daily_pnl_pct=daily_pnl_pct,
    )
    workspace = build_workspace_snapshot(
        store,
        owner_id=ticket.owner_id,
        account=account,
        marks=marks,
    )
    if isinstance(ticket, TradeTicket):
        result = evaluate_trade_workspace(ticket, snapshot, workspace)
    else:
        result = evaluate_lifecycle_workspace(ticket, snapshot, workspace)
    if result.decision == RiskDecision.VETO:
        _save_checkpoint(store, ticket, CheckpointState.FAILED, result.explanation)
        raise StoreError(f"fresh risk veto blocked execute_order: {result.explanation}")


def _order_request(
    ticket: TradeTicket | LifecycleTicket,
    *,
    account_id: str,
    user_id: str,
    store: SqliteStore,
) -> OrderRequest:
    client_order_id = client_order_id_for(ticket.ticket_id)
    if isinstance(ticket, TradeTicket):
        return OrderRequest(
            account_id=account_id,
            user_id=user_id,
            fund_id=ticket.fund_id,
            client_order_id=client_order_id,
            ticker=ticket.ticker,
            side=ticket.side,
            quantity=ticket.quantity,
            order_type=OrderType.LIMIT,
            limit_price=ticket.target_entry,
            stop_loss=ticket.stop_loss,
            take_profit=ticket.take_profit,
        )
    if ticket.action == LifecycleAction.ADD:
        assert ticket.quantity is not None
        price = _mark_from_ticket(ticket)
        return OrderRequest(
            account_id=account_id,
            user_id=user_id,
            fund_id=ticket.fund_id,
            client_order_id=client_order_id,
            ticker=ticket.ticker,
            side=TradeSide.BUY,
            quantity=ticket.quantity,
            order_type=OrderType.LIMIT,
            limit_price=price,
        )
    quantity = ticket.quantity
    if ticket.action == LifecycleAction.CLOSE:
        quantity = _held_quantity(store, ticket)
    if quantity is None:
        raise StoreError(f"{ticket.action} requires quantity")
    price = _mark_from_ticket(ticket)
    return OrderRequest(
        account_id=account_id,
        user_id=user_id,
        fund_id=ticket.fund_id,
        client_order_id=client_order_id,
        ticker=ticket.ticker,
        side=TradeSide.SELL,
        quantity=quantity,
        order_type=OrderType.LIMIT,
        limit_price=price,
    )


def _replace_stop(
    store: SqliteStore,
    broker: BrokerAdapter,
    ticket: LifecycleTicket,
    account_id: str,
    user_id: str,
) -> BrokerOrder:
    if ticket.new_stop is None:
        raise StoreError("ADJUST_STOP requires new_stop")
    stop_order = _working_stop(store, broker, ticket, account_id, user_id)
    if stop_order is None:
        request = OrderRequest(
            account_id=account_id,
            user_id=user_id,
            fund_id=ticket.fund_id,
            client_order_id=client_order_id_for(ticket.ticket_id),
            ticker=ticket.ticker,
            side=TradeSide.SELL,
            quantity=_held_quantity(store, ticket),
            order_type=OrderType.STOP,
            stop_price=ticket.new_stop,
        )
        return broker.submit_order(request)
    return broker.replace_stop(
        account_id=account_id,
        user_id=user_id,
        order_id=stop_order.order_id,
        stop_price=ticket.new_stop,
        client_order_id=client_order_id_for(ticket.ticket_id),
    )


def _working_stop(
    store: SqliteStore,
    broker: BrokerAdapter,
    ticket: LifecycleTicket,
    account_id: str,
    user_id: str,
) -> BrokerOrder | None:
    for prior in store.list_trade_tickets(ticket.fund_id, ticket.owner_id):
        if prior.agent_id != ticket.agent_id or prior.ticker != ticket.ticker:
            continue
        if prior.status != TicketStatus.EXECUTED:
            continue
        try:
            parent = broker.get_order_by_client_id(
                account_id=account_id,
                user_id=user_id,
                client_order_id=client_order_id_for(prior.ticket_id),
            )
        except ExecutionError:
            continue
        for leg in parent.legs:
            if leg.order_type == OrderType.STOP and leg.is_open:
                return leg
        if parent.order_type == OrderType.STOP and parent.is_open:
            return parent
    return None


def _post_fill_and_execute(
    store: SqliteStore,
    ticket: TradeTicket | LifecycleTicket,
    order: BrokerOrder,
) -> TradeTicket | LifecycleTicket:
    price = order.filled_avg_price
    quantity = order.filled_quantity if order.filled_quantity > ZERO else order.quantity
    if price is None:
        raise StoreError("filled order is missing filled_avg_price")
    signed = -(quantity * price) if order.side == TradeSide.BUY else quantity * price
    before = realized_pnl(
        store.list_ledger_events(ticket.fund_id, ticket.owner_id),
        fund_id=ticket.fund_id,
        owner_id=ticket.owner_id,
    )
    store.append_ledger_event(
        LedgerEvent(
            fund_id=ticket.fund_id,
            owner_id=ticket.owner_id,
            event_type=LedgerEventType.FILL,
            cash_amount=signed,
            ticker=ticket.ticker,
            quantity=quantity,
            price=price,
            agent_id=ticket.agent_id,
            side=order.side,
            idempotency_key=order.client_order_id,
        )
    )
    executed = _mark_executed(store, ticket, f"filled {quantity} at {price}")
    if isinstance(ticket, LifecycleTicket) and ticket.action == LifecycleAction.CLOSE:
        after = realized_pnl(
            store.list_ledger_events(ticket.fund_id, ticket.owner_id),
            fund_id=ticket.fund_id,
            owner_id=ticket.owner_id,
        )
        pnl = after - before
        outcome = TradeOutcome.SCRATCH
        if pnl > ZERO:
            outcome = TradeOutcome.WIN
        elif pnl < ZERO:
            outcome = TradeOutcome.LOSS
        record_closed_trade(
            store,
            fund_id=ticket.fund_id,
            owner_id=ticket.owner_id,
            agent_id=ticket.agent_id,
            ticker=ticket.ticker,
            outcome=outcome,
            realized_pnl=pnl,
            exit_reason=ticket.thesis_review,
            lesson=f"Closed {ticket.ticker} with realized P&L {pnl}",
        )
    return executed


def _mark_executed(
    store: SqliteStore,
    ticket: TradeTicket | LifecycleTicket,
    detail: str,
) -> TradeTicket | LifecycleTicket:
    executed = ticket.model_copy(update={"status": TicketStatus.EXECUTED})
    if isinstance(executed, TradeTicket):
        store.save_trade_ticket(executed)
    else:
        store.save_lifecycle_ticket(executed)
    checkpoint = store.get_checkpoint(ticket.ticket_id, ticket.fund_id, ticket.owner_id)
    _save_checkpoint(
        store,
        executed,
        CheckpointState.FILLED,
        detail,
        None if checkpoint is None else checkpoint.client_order_id,
        None if checkpoint is None else checkpoint.broker_order_id,
    )
    return executed


def _held_quantity(store: SqliteStore, ticket: LifecycleTicket) -> Decimal:
    for position in store.positions(ticket.fund_id, ticket.owner_id):
        if position.agent_id == ticket.agent_id and position.ticker == ticket.ticker:
            return position.quantity
    raise StoreError(f"no open position for {ticket.ticker}")


def _mark_from_ticket(ticket: LifecycleTicket) -> Decimal:
    for citation in ticket.cited_tools:
        if citation.tool_name == "get_snapshot":
            parts = citation.summary.split()
            return Decimal(parts[-1])
    raise StoreError("lifecycle execute requires a snapshot mark citation")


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
    if lifecycle is None:
        raise StoreError(f"ticket {ticket_id} was not found")
    return lifecycle


def _save_checkpoint(
    store: SqliteStore,
    ticket: TradeTicket | LifecycleTicket,
    state: CheckpointState,
    detail: str,
    client_order_id: str | None = None,
    broker_order_id: str | None = None,
) -> None:
    store.save_checkpoint(
        TicketCheckpoint(
            ticket_id=ticket.ticket_id,
            fund_id=ticket.fund_id,
            owner_id=ticket.owner_id,
            agent_id=ticket.agent_id,
            state=state,
            client_order_id=client_order_id,
            broker_order_id=broker_order_id,
            detail=detail,
        )
    )
