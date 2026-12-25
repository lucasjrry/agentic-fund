from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from src.memory.errors import LedgerError
from src.schemas.ledger import LedgerEvent, LedgerEventType
from src.schemas.portfolio import Position
from src.schemas.tickets import TradeSide

ZERO = Decimal("0")


@dataclass
class _Lot:
    quantity: Decimal = ZERO
    avg_cost: Decimal = ZERO
    realized_pnl: Decimal = ZERO


@dataclass
class LedgerBook:
    fund_id: UUID
    owner_id: str
    cash: Decimal = ZERO
    realized_pnl: Decimal = ZERO
    lots: dict[tuple[UUID, str], _Lot] = field(default_factory=dict)


def sorted_events(events: Sequence[LedgerEvent]) -> list[LedgerEvent]:
    # Stable sort keeps append order when timestamps match, so a fill cannot
    # jump ahead of the deposit that funded it.
    return sorted(events, key=lambda event: event.occurred_at)


def cash_delta(event: LedgerEvent) -> Decimal:
    if event.event_type == LedgerEventType.DEPOSIT:
        return event.cash_amount
    if event.event_type == LedgerEventType.WITHDRAWAL:
        return -event.cash_amount
    if event.event_type == LedgerEventType.FILL:
        fee = event.fee or ZERO
        return event.cash_amount - fee
    if event.event_type in {LedgerEventType.FEE, LedgerEventType.DIVIDEND}:
        return event.cash_amount
    raise LedgerError(f"unsupported ledger event type {event.event_type}")


def cash_balance(events: Sequence[LedgerEvent]) -> Decimal:
    total = ZERO
    for event in sorted_events(events):
        total += cash_delta(event)
    return total


def replay_ledger(
    events: Sequence[LedgerEvent],
    *,
    fund_id: UUID,
    owner_id: str,
) -> LedgerBook:
    book = LedgerBook(fund_id=fund_id, owner_id=owner_id)
    for event in sorted_events(events):
        _apply_event(book, event)
    return book


def derive_positions(
    events: Sequence[LedgerEvent],
    *,
    fund_id: UUID,
    owner_id: str,
    marks: Mapping[str, Decimal] | None = None,
) -> list[Position]:
    book = replay_ledger(events, fund_id=fund_id, owner_id=owner_id)
    return positions_from_book(book, marks=marks)


def positions_from_book(
    book: LedgerBook,
    *,
    marks: Mapping[str, Decimal] | None = None,
) -> list[Position]:
    positions: list[Position] = []
    for (agent_id, ticker), lot in sorted(
        book.lots.items(), key=lambda item: (str(item[0][0]), item[0][1])
    ):
        if lot.quantity <= ZERO:
            continue
        market_price = None if marks is None else marks.get(ticker)
        unrealized = None
        if market_price is not None:
            unrealized = (market_price - lot.avg_cost) * lot.quantity
        positions.append(
            Position(
                fund_id=book.fund_id,
                owner_id=book.owner_id,
                agent_id=agent_id,
                ticker=ticker,
                quantity=lot.quantity,
                avg_cost=lot.avg_cost,
                market_price=market_price,
                unrealized_pnl=unrealized,
            )
        )
    return positions


def realized_pnl(events: Sequence[LedgerEvent], *, fund_id: UUID, owner_id: str) -> Decimal:
    return replay_ledger(events, fund_id=fund_id, owner_id=owner_id).realized_pnl


def unrealized_pnl(positions: Sequence[Position]) -> Decimal:
    total = ZERO
    for position in positions:
        if position.unrealized_pnl is None:
            raise LedgerError("unrealized P&L requires a mark on every open position")
        total += position.unrealized_pnl
    return total


def market_value(positions: Sequence[Position]) -> Decimal:
    total = ZERO
    for position in positions:
        if position.market_price is None:
            raise LedgerError("NAV requires a mark on every open position")
        total += position.quantity * position.market_price
    return total


def _apply_event(book: LedgerBook, event: LedgerEvent) -> None:
    if event.fund_id != book.fund_id or event.owner_id != book.owner_id:
        raise LedgerError("ledger event fund_id and owner_id must match the book")

    next_cash = book.cash + cash_delta(event)
    if next_cash < ZERO:
        raise LedgerError("ledger event would make cash negative")

    if event.event_type == LedgerEventType.FILL:
        _apply_fill(book, event)

    book.cash = next_cash


def _apply_fill(book: LedgerBook, event: LedgerEvent) -> None:
    assert event.agent_id is not None
    assert event.ticker is not None
    assert event.quantity is not None
    assert event.price is not None
    assert event.side is not None

    key = (event.agent_id, event.ticker)
    lot = book.lots.setdefault(key, _Lot())
    fee = event.fee or ZERO

    if event.side == TradeSide.BUY:
        new_quantity = lot.quantity + event.quantity
        lot.avg_cost = (
            (lot.avg_cost * lot.quantity) + (event.price * event.quantity)
        ) / new_quantity
        lot.quantity = new_quantity
        return

    if event.quantity > lot.quantity:
        raise LedgerError("sell quantity exceeds the open long position")
    lot.realized_pnl += (event.price - lot.avg_cost) * event.quantity - fee
    book.realized_pnl += (event.price - lot.avg_cost) * event.quantity - fee
    lot.quantity -= event.quantity
    if lot.quantity == ZERO:
        lot.avg_cost = ZERO
