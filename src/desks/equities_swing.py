from datetime import datetime, timedelta
from decimal import Decimal

from src.data.protocol import MarketDataProvider
from src.desks.base import (
    DEFAULT_COOLDOWN,
    DeskCycleResult,
    apply_risk_and_persist,
    build_memo,
    cycle_now,
    in_cooldown,
    load_desk_context,
    refresh_outlook,
    research_ticker,
    save_entry_journal,
)
from src.desks.reasoner import Reasoner
from src.desks.technicals import whole_shares
from src.firm.workspace_snapshot import AccountSnapshot
from src.memory.store import SqliteStore
from src.schemas.desk import HoldingHorizon
from src.schemas.portfolio import Position
from src.schemas.research import ToolCitation
from src.schemas.tickets import (
    LifecycleAction,
    LifecycleTicket,
    TradeSide,
    TradeTicket,
    pending_decision_trace,
)

SWING_WATCHLIST = ("AAPL",)
ZERO = Decimal("0")
STOP_PCT = Decimal("0.95")
TARGET_PCT = Decimal("1.10")
ADD_PCT = Decimal("1.03")


def run_equities_swing(
    store: SqliteStore,
    market_data: MarketDataProvider,
    reasoner: Reasoner,
    account: AccountSnapshot,
    *,
    fund_id,
    owner_id: str,
    agent_id,
    daily_pnl_pct: Decimal = ZERO,
    now: datetime | None = None,
    cooldown: timedelta = DEFAULT_COOLDOWN,
    watchlist: tuple[str, ...] = SWING_WATCHLIST,
) -> DeskCycleResult:
    as_of = cycle_now(now)
    context = load_desk_context(
        store,
        market_data,
        fund_id=fund_id,
        owner_id=owner_id,
        agent_id=agent_id,
        tickers=list(watchlist),
        daily_pnl_pct=daily_pnl_pct,
        now=as_of,
    )
    outlook = refresh_outlook(store, market_data, reasoner, context)
    open_positions = [
        position
        for position in context.positions
        if position.agent_id == context.desk.agent_id and position.quantity > ZERO
    ]
    if open_positions:
        return _review_position(
            store,
            market_data,
            reasoner,
            account,
            context,
            outlook,
            open_positions[0],
            cooldown,
        )
    ticker = watchlist[0]
    facts, narrative = research_ticker(store, market_data, reasoner, context, ticker)
    memo = build_memo(store, context, facts, narrative)
    if facts.trailing_return <= ZERO:
        return DeskCycleResult(
            memo=memo,
            outlook=outlook,
            ticket=None,
            skipped_reason="no swing setup",
        )
    dedup_key = f"equities_swing:{ticker}:buy"
    if in_cooldown(store, context, dedup_key, cooldown):
        return DeskCycleResult(
            memo=memo,
            outlook=outlook,
            ticket=None,
            skipped_reason="cooldown",
        )
    price = facts.price
    budget = context.nav * (context.desk.sub_book_budget_pct / Decimal("100"))
    quantity = whole_shares(min(budget, context.fund.max_notional_per_trade), price)
    if quantity <= ZERO:
        return DeskCycleResult(
            memo=memo,
            outlook=outlook,
            ticket=None,
            skipped_reason="size rounds to zero",
        )
    synthesis = reasoner.pm_synthesis(facts, narrative)
    ticket = TradeTicket(
        fund_id=context.fund.fund_id,
        owner_id=context.fund.owner_id,
        agent_id=context.desk.agent_id,
        memo_id=memo.memo_id,
        ticker=ticker,
        side=TradeSide.BUY,
        quantity=quantity,
        target_entry=price,
        stop_loss=price * STOP_PCT,
        take_profit=price * TARGET_PCT,
        holding_horizon=HoldingHorizon.SWING,
        thesis=narrative.thesis,
        bull_case=narrative.bull_case,
        bear_case=narrative.bear_case,
        invalidation=narrative.invalidation,
        portfolio_impact=synthesis,
        confidence=Decimal("0.58"),
        cited_tools=list(facts.citations),
        decision_trace=pending_decision_trace(
            data_pulled="; ".join(item.summary for item in facts.citations),
            bull_case=narrative.bull_case,
            bear_case=narrative.bear_case,
            synthesis=synthesis,
        ),
        dedup_key=dedup_key,
        created_at=as_of,
    )
    persisted = apply_risk_and_persist(store, context, ticket, account, reasoner)
    if isinstance(persisted, TradeTicket):
        save_entry_journal(store, persisted)
    return DeskCycleResult(memo=memo, outlook=outlook, ticket=persisted)


def _review_position(
    store,
    market_data,
    reasoner,
    account,
    context,
    outlook,
    position: Position,
    cooldown,
) -> DeskCycleResult:
    facts, narrative = research_ticker(store, market_data, reasoner, context, position.ticker)
    memo = build_memo(store, context, facts, narrative)
    price = facts.price
    stop = position.avg_cost * STOP_PCT
    target = position.avg_cost * TARGET_PCT
    action = LifecycleAction.HOLD
    quantity = None
    new_stop = None
    if price <= stop:
        action = LifecycleAction.CLOSE
    elif price >= target:
        action = LifecycleAction.TRIM
        quantity = max(position.quantity / Decimal("2"), Decimal("1"))
        if quantity > position.quantity:
            quantity = position.quantity
    elif price >= position.avg_cost * ADD_PCT and facts.trailing_return > ZERO:
        action = LifecycleAction.ADD
        quantity = Decimal("1")
    elif price <= position.avg_cost * Decimal("0.97"):
        action = LifecycleAction.ADJUST_STOP
        new_stop = price * Decimal("0.98")
    dedup_key = f"equities_swing:{position.ticker}:{action}"
    if in_cooldown(store, context, dedup_key, cooldown):
        return DeskCycleResult(
            memo=memo,
            outlook=outlook,
            ticket=None,
            skipped_reason="cooldown",
        )
    synthesis = reasoner.pm_synthesis(facts, narrative)
    ticket = LifecycleTicket(
        fund_id=context.fund.fund_id,
        owner_id=context.fund.owner_id,
        agent_id=context.desk.agent_id,
        ticker=position.ticker,
        action=action,
        quantity=quantity,
        new_stop=new_stop,
        thesis_review=(
            f"{position.ticker} mark {price} versus cost {position.avg_cost}: {synthesis}"
        ),
        cited_tools=[
            *facts.citations,
            ToolCitation(
                tool_name="ledger_position",
                as_of=context.now,
                summary=(
                    f"{position.ticker} quantity {position.quantity} "
                    f"avg cost {position.avg_cost} mark {price}"
                ),
            ),
        ],
        decision_trace=pending_decision_trace(
            data_pulled="; ".join(item.summary for item in facts.citations),
            bull_case=narrative.bull_case,
            bear_case=narrative.bear_case,
            synthesis=synthesis,
        ),
        dedup_key=dedup_key,
        created_at=context.now,
    )
    persisted = apply_risk_and_persist(store, context, ticket, account, reasoner)
    return DeskCycleResult(memo=memo, outlook=outlook, ticket=persisted)
