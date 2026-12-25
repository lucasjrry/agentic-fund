from decimal import Decimal
from uuid import UUID

from src.schemas.portfolio import Position

ZERO = Decimal("0")


def mark_price(position: Position) -> Decimal:
    if position.market_price is not None:
        return position.market_price
    return position.avg_cost


def signed_notional(position: Position) -> Decimal:
    return position.quantity * mark_price(position)


def gross_notional(positions: list[Position]) -> Decimal:
    return sum((abs(signed_notional(position)) for position in positions), ZERO)


def net_notional(positions: list[Position]) -> Decimal:
    return sum((signed_notional(position) for position in positions), ZERO)


def desk_notional(positions: list[Position], agent_id: UUID) -> Decimal:
    desk_positions = [position for position in positions if position.agent_id == agent_id]
    return gross_notional(desk_positions)


def gross_exposure_ratio(positions: list[Position], nav: Decimal) -> Decimal:
    return gross_notional(positions) / nav


def net_exposure_ratio(positions: list[Position], nav: Decimal) -> Decimal:
    return net_notional(positions) / nav


def find_position(
    positions: list[Position],
    *,
    fund_id: UUID,
    agent_id: UUID,
    ticker: str,
) -> Position | None:
    for position in positions:
        if (
            position.fund_id == fund_id
            and position.agent_id == agent_id
            and position.ticker == ticker
        ):
            return position
    return None


def find_mark(
    positions: list[Position],
    *,
    fund_id: UUID,
    ticker: str,
    agent_id: UUID | None = None,
) -> Decimal | None:
    if agent_id is not None:
        owned = find_position(positions, fund_id=fund_id, agent_id=agent_id, ticker=ticker)
        if owned is not None:
            price = mark_price(owned)
            if price > ZERO:
                return price
    for position in positions:
        if position.fund_id == fund_id and position.ticker == ticker:
            price = mark_price(position)
            if price > ZERO:
                return price
    return None


def apply_quantity_delta(
    positions: list[Position],
    *,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
    ticker: str,
    quantity_delta: Decimal,
    price: Decimal,
) -> list[Position]:
    projected = [position.model_copy() for position in positions]
    for index, position in enumerate(projected):
        if (
            position.fund_id == fund_id
            and position.agent_id == agent_id
            and position.ticker == ticker
        ):
            projected[index] = position.model_copy(
                update={
                    "quantity": position.quantity + quantity_delta,
                    "market_price": price,
                }
            )
            return projected
    projected.append(
        Position(
            fund_id=fund_id,
            owner_id=owner_id,
            agent_id=agent_id,
            ticker=ticker,
            quantity=quantity_delta,
            avg_cost=price,
            market_price=price,
        )
    )
    return projected
