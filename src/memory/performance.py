from collections.abc import Mapping, Sequence
from decimal import Decimal
from uuid import UUID

from pydantic import Field

from src.memory.errors import LedgerError
from src.memory.ledger import (
    ZERO,
    cash_balance,
    derive_positions,
    market_value,
    realized_pnl,
    sorted_events,
    unrealized_pnl,
)
from src.schemas.common import AwareDatetime, SchemaModel
from src.schemas.fund import FundConfig
from src.schemas.ledger import LedgerEvent, LedgerEventType

HUNDRED = Decimal("100")


class ValuationPoint(SchemaModel):
    as_of: AwareDatetime
    marks: dict[str, Decimal] = Field(default_factory=dict)


class FundPerformance(SchemaModel):
    cash: Decimal
    nav: Decimal
    total_pnl: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    twr: Decimal
    twr_pct: Decimal
    target_return_pct: Decimal
    target_progress: Decimal | None


def net_external_flow(events: Sequence[LedgerEvent]) -> Decimal:
    total = ZERO
    for event in events:
        if event.event_type == LedgerEventType.DEPOSIT:
            total += event.cash_amount
        elif event.event_type == LedgerEventType.WITHDRAWAL:
            total -= event.cash_amount
    return total


def nav_at(
    events: Sequence[LedgerEvent],
    *,
    fund_id: UUID,
    owner_id: str,
    as_of,
    marks: Mapping[str, Decimal],
    inclusive: bool = True,
) -> Decimal:
    relevant = [
        event
        for event in events
        if (event.occurred_at <= as_of if inclusive else event.occurred_at < as_of)
    ]
    cash = cash_balance(relevant)
    positions = derive_positions(
        relevant,
        fund_id=fund_id,
        owner_id=owner_id,
        marks=marks,
    )
    return cash + market_value(positions)


def time_weighted_return(
    events: Sequence[LedgerEvent],
    valuations: Sequence[ValuationPoint],
    *,
    fund_id: UUID,
    owner_id: str,
) -> Decimal:
    if not valuations:
        raise LedgerError("TWR requires at least one valuation point")

    ordered_vals = sorted(valuations, key=lambda point: point.as_of)
    ordered_events = sorted_events(events)
    start = ordered_vals[0]
    prev_nav = nav_at(
        ordered_events,
        fund_id=fund_id,
        owner_id=owner_id,
        as_of=start.as_of,
        marks=start.marks,
    )
    if prev_nav <= ZERO:
        raise LedgerError("TWR requires a positive starting NAV")

    growth = Decimal("1")
    prev_time = start.as_of
    prev_marks = start.marks

    for valuation in ordered_vals[1:]:
        period_start_nav = prev_nav
        flows = [
            event
            for event in ordered_events
            if event.event_type in {LedgerEventType.DEPOSIT, LedgerEventType.WITHDRAWAL}
            and prev_time < event.occurred_at <= valuation.as_of
        ]
        for flow in flows:
            nav_before = nav_at(
                ordered_events,
                fund_id=fund_id,
                owner_id=owner_id,
                as_of=flow.occurred_at,
                marks=prev_marks,
                inclusive=False,
            )
            if period_start_nav <= ZERO:
                raise LedgerError("TWR subperiod starting NAV must be positive")
            growth *= nav_before / period_start_nav
            signed_flow = (
                flow.cash_amount
                if flow.event_type == LedgerEventType.DEPOSIT
                else -flow.cash_amount
            )
            period_start_nav = nav_before + signed_flow
            prev_time = flow.occurred_at

        nav_end = nav_at(
            ordered_events,
            fund_id=fund_id,
            owner_id=owner_id,
            as_of=valuation.as_of,
            marks=valuation.marks,
        )
        if period_start_nav <= ZERO:
            raise LedgerError("TWR subperiod starting NAV must be positive")
        growth *= nav_end / period_start_nav
        prev_nav = nav_end
        prev_time = valuation.as_of
        prev_marks = valuation.marks

    return growth - Decimal("1")


def fund_performance(
    *,
    fund: FundConfig,
    events: Sequence[LedgerEvent],
    marks: Mapping[str, Decimal],
    valuations: Sequence[ValuationPoint],
) -> FundPerformance:
    cash = cash_balance(events)
    positions = derive_positions(
        events,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        marks=marks,
    )
    nav = cash + market_value(positions)
    realized = realized_pnl(events, fund_id=fund.fund_id, owner_id=fund.owner_id)
    unrealized = unrealized_pnl(positions)
    twr = time_weighted_return(
        events,
        valuations,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
    )
    twr_pct = twr * HUNDRED
    target_progress = None if fund.target_return_pct == ZERO else twr_pct / fund.target_return_pct
    return FundPerformance(
        cash=cash,
        nav=nav,
        total_pnl=nav - net_external_flow(events),
        realized_pnl=realized,
        unrealized_pnl=unrealized,
        twr=twr,
        twr_pct=twr_pct,
        target_return_pct=fund.target_return_pct,
        target_progress=target_progress,
    )
