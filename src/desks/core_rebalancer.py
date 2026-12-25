from datetime import datetime, timedelta
from decimal import Decimal

from src.data.models import BarTimeframe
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
from src.desks.technicals import inverse_vol_weights, realized_volatility, whole_shares
from src.firm.workspace_snapshot import AccountSnapshot
from src.memory.store import SqliteStore
from src.schemas.desk import HoldingHorizon
from src.schemas.tickets import (
    TicketStatus,
    TradeSide,
    TradeTicket,
    pending_decision_trace,
)

CORE_UNIVERSE = ("SPY", "QQQ")
DRIFT_THRESHOLD = Decimal("0.05")
ZERO = Decimal("0")


def run_core_rebalancer(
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
    universe: tuple[str, ...] = CORE_UNIVERSE,
) -> DeskCycleResult:
    as_of = cycle_now(now)
    context = load_desk_context(
        store,
        market_data,
        fund_id=fund_id,
        owner_id=owner_id,
        agent_id=agent_id,
        tickers=list(universe),
        daily_pnl_pct=daily_pnl_pct,
        now=as_of,
    )
    outlook = refresh_outlook(store, market_data, reasoner, context)
    proposal = _propose_rebalance(market_data, context, universe, as_of)
    if proposal is None:
        return DeskCycleResult(memo=None, outlook=outlook, ticket=None, skipped_reason="no drift")
    ticker, side, quantity, price = proposal
    dedup_key = f"core_rebalancer:{ticker}:{side}"
    if in_cooldown(store, context, dedup_key, cooldown):
        return DeskCycleResult(
            memo=None,
            outlook=outlook,
            ticket=None,
            skipped_reason="cooldown",
        )
    facts, narrative = research_ticker(store, market_data, reasoner, context, ticker)
    memo = build_memo(store, context, facts, narrative)
    synthesis = reasoner.pm_synthesis(facts, narrative)
    ticket = TradeTicket(
        fund_id=context.fund.fund_id,
        owner_id=context.fund.owner_id,
        agent_id=context.desk.agent_id,
        memo_id=memo.memo_id,
        ticker=ticker,
        side=side,
        quantity=quantity,
        target_entry=price,
        stop_loss=price * Decimal("0.95"),
        take_profit=price * Decimal("1.08"),
        holding_horizon=HoldingHorizon.CORE,
        thesis=narrative.thesis,
        bull_case=narrative.bull_case,
        bear_case=narrative.bear_case,
        invalidation=narrative.invalidation,
        portfolio_impact=synthesis,
        confidence=Decimal("0.55"),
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
    if isinstance(persisted, TradeTicket) and persisted.status != TicketStatus.REJECTED:
        save_entry_journal(store, persisted)
    return DeskCycleResult(memo=memo, outlook=outlook, ticket=persisted)


def _propose_rebalance(market_data, context, universe, now):
    vols: dict[str, Decimal] = {}
    prices: dict[str, Decimal] = {}
    for ticker in universe:
        bars = market_data.get_bars(
            ticker,
            BarTimeframe.DAY_1,
            now - timedelta(days=40),
            now,
        )
        vols[ticker] = realized_volatility(bars)
        prices[ticker] = context.marks[ticker]
    targets = inverse_vol_weights(vols)
    held = {
        position.ticker: position
        for position in context.positions
        if position.agent_id == context.desk.agent_id
    }
    best: tuple[str, TradeSide, Decimal, Decimal] | None = None
    best_drift = ZERO
    for ticker, target_weight in targets.items():
        price = prices[ticker]
        current_notional = held[ticker].quantity * price if ticker in held else ZERO
        current_weight = current_notional / context.nav if context.nav > ZERO else ZERO
        drift = target_weight - current_weight
        if abs(drift) < DRIFT_THRESHOLD:
            continue
        target_notional = target_weight * context.nav
        quantity = whole_shares(abs(target_notional - current_notional), price)
        if quantity <= ZERO:
            continue
        side = TradeSide.BUY if drift > ZERO else TradeSide.SELL
        if side == TradeSide.SELL and ticker in held:
            quantity = min(quantity, held[ticker].quantity)
        if abs(drift) > best_drift:
            best_drift = abs(drift)
            best = (ticker, side, quantity, price)
    return best
