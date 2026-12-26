from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

from src.data.protocol import MarketDataProvider
from src.desks.facts import pull_outlook_facts, pull_research_facts
from src.desks.grounding import assert_numbers_grounded, grounded_values
from src.desks.reasoner import FakeReasoner, MemoNarrative, Reasoner, ResearchFacts
from src.firm.workspace_risk import evaluate_lifecycle_workspace, evaluate_trade_workspace
from src.firm.workspace_snapshot import AccountSnapshot
from src.memory.feedback import lesson_citation_summary, retrieve_lessons
from src.memory.snapshot import build_risk_snapshot
from src.memory.store import SqliteStore
from src.memory.workspace_snapshot import build_workspace_snapshot
from src.schemas.common import utc_now
from src.schemas.desk import AgentDeskConfig
from src.schemas.fund import FundConfig
from src.schemas.outlook import MarketOutlook
from src.schemas.portfolio import Position, ThesisJournal
from src.schemas.research import ResearchMemo, ToolCitation
from src.schemas.tickets import (
    DecisionTraceEntry,
    DecisionTraceStep,
    LifecycleTicket,
    RiskCheckResult,
    RiskDecision,
    TicketStatus,
    TradeTicket,
)

DEFAULT_COOLDOWN = timedelta(hours=24)


@dataclass
class DeskCycleResult:
    memo: ResearchMemo | None
    outlook: MarketOutlook
    ticket: TradeTicket | LifecycleTicket | None
    skipped_reason: str | None = None


@dataclass
class DeskContext:
    fund: FundConfig
    desk: AgentDeskConfig
    cash: Decimal
    nav: Decimal
    positions: list[Position]
    marks: dict[str, Decimal]
    now: datetime
    daily_pnl_pct: Decimal


def load_desk_context(
    store: SqliteStore,
    market_data: MarketDataProvider,
    *,
    fund_id: UUID,
    owner_id: str,
    agent_id: UUID,
    tickers: list[str],
    daily_pnl_pct: Decimal,
    now: datetime,
) -> DeskContext:
    fund = store.get_fund(fund_id, owner_id)
    desk = store.get_agent(fund_id, owner_id, agent_id)
    if fund is None or desk is None:
        raise ValueError("fund and desk must exist before a desk cycle")
    marks: dict[str, Decimal] = {}
    positions = store.positions(fund_id, owner_id)
    needed = {position.ticker for position in positions}
    needed.update(tickers)
    for ticker in needed:
        marks[ticker] = market_data.get_snapshot(ticker).price
    marked_positions = store.positions(fund_id, owner_id, marks=marks)
    cash = store.cash_balance(fund_id, owner_id)
    nav = cash + sum(
        (position.quantity * (position.market_price or Decimal("0")))
        for position in marked_positions
    )
    return DeskContext(
        fund=fund,
        desk=desk,
        cash=cash,
        nav=nav,
        positions=marked_positions,
        marks=marks,
        now=now,
        daily_pnl_pct=daily_pnl_pct,
    )


def refresh_outlook(
    store: SqliteStore,
    market_data: MarketDataProvider,
    reasoner: Reasoner,
    context: DeskContext,
) -> MarketOutlook:
    previous = store.get_market_outlook(
        context.fund.fund_id,
        context.fund.owner_id,
        context.desk.agent_id,
    )
    facts = pull_outlook_facts(
        market_data,
        context.now,
        previous.tape if previous is not None else None,
    )
    narrative = reasoner.market_outlook(facts)
    allowed = grounded_values(facts.citations, facts.proxy_returns.values())
    assert_numbers_grounded(narrative.relative_strength_notes, allowed)
    outlook = MarketOutlook(
        fund_id=context.fund.fund_id,
        owner_id=context.fund.owner_id,
        agent_id=context.desk.agent_id,
        as_of=context.now,
        tape=narrative.tape,
        areas_of_interest=list(narrative.areas_of_interest),
        areas_to_deemphasize=list(narrative.areas_to_deemphasize),
        relative_strength_notes=narrative.relative_strength_notes,
        watchlist=list(narrative.watchlist),
        cited_tools=list(facts.citations),
        changed_since_last=narrative.changed_since_last,
    )
    return store.save_market_outlook(outlook)


def build_memo(
    store: SqliteStore,
    context: DeskContext,
    facts: ResearchFacts,
    narrative: MemoNarrative,
) -> ResearchMemo:
    allowed = grounded_values(
        facts.citations,
        [facts.price, facts.trailing_return, facts.volatility],
    )
    for text in (
        narrative.thesis,
        narrative.bull_case,
        narrative.bear_case,
        narrative.invalidation,
    ):
        assert_numbers_grounded(text, allowed)
    memo = ResearchMemo(
        fund_id=context.fund.fund_id,
        owner_id=context.fund.owner_id,
        agent_id=context.desk.agent_id,
        ticker=facts.ticker,
        as_of=context.now,
        thesis=narrative.thesis,
        bull_case=narrative.bull_case,
        bear_case=narrative.bear_case,
        invalidation=narrative.invalidation,
        cited_tools=list(facts.citations),
    )
    return store.save_memo(memo)


def in_cooldown(
    store: SqliteStore,
    context: DeskContext,
    dedup_key: str,
    cooldown: timedelta,
) -> bool:
    tickets: list[TradeTicket | LifecycleTicket] = [
        *store.list_trade_tickets(context.fund.fund_id, context.fund.owner_id),
        *store.list_lifecycle_tickets(context.fund.fund_id, context.fund.owner_id),
    ]
    for ticket in tickets:
        if ticket.agent_id != context.desk.agent_id or ticket.dedup_key != dedup_key:
            continue
        if context.now - ticket.created_at < cooldown:
            return True
    return False


def apply_risk_and_persist(
    store: SqliteStore,
    context: DeskContext,
    ticket: TradeTicket | LifecycleTicket,
    account: AccountSnapshot,
    reasoner: Reasoner,
) -> TradeTicket | LifecycleTicket:
    snapshot = build_risk_snapshot(
        store,
        fund_id=context.fund.fund_id,
        owner_id=context.fund.owner_id,
        agent_id=context.desk.agent_id,
        marks=context.marks,
        daily_pnl_pct=context.daily_pnl_pct,
    )
    workspace = build_workspace_snapshot(
        store,
        owner_id=context.fund.owner_id,
        account=account,
        marks=context.marks,
    )
    if isinstance(ticket, TradeTicket):
        result = evaluate_trade_workspace(ticket, snapshot, workspace)
    else:
        result = evaluate_lifecycle_workspace(ticket, snapshot, workspace)
    explanation = reasoner.risk_explanation(result)
    _assert_ticket_grounded(ticket)
    updated = _apply_risk_result(ticket, result, explanation)
    if isinstance(updated, TradeTicket):
        persisted = store.save_trade_ticket(updated)
    else:
        persisted = store.save_lifecycle_ticket(updated)
    mark = context.marks.get(persisted.ticker, Decimal("0"))
    from src.orchestration.autonomy import route_ticket

    return route_ticket(store, persisted, mark=mark)


def research_ticker(
    store: SqliteStore,
    market_data: MarketDataProvider,
    reasoner: Reasoner,
    context: DeskContext,
    ticker: str,
) -> tuple[ResearchFacts, MemoNarrative]:
    facts, *_ = pull_research_facts(market_data, ticker, context.now)
    lessons = retrieve_lessons(
        store,
        fund_id=context.fund.fund_id,
        owner_id=context.fund.owner_id,
        agent_id=context.desk.agent_id,
        ticker=ticker,
    )
    citation = ToolCitation(
        tool_name="feedback_memory",
        as_of=context.now,
        summary=lesson_citation_summary(lessons),
    )
    facts = ResearchFacts(
        ticker=facts.ticker,
        price=facts.price,
        trailing_return=facts.trailing_return,
        volatility=facts.volatility,
        news_headlines=facts.news_headlines,
        earnings_dates=facts.earnings_dates,
        lessons=tuple(lessons),
        citations=(*facts.citations, citation),
    )
    narrative = reasoner.research_memo(facts)
    return facts, narrative


def default_reasoner() -> Reasoner:
    return FakeReasoner()


def _apply_risk_result(
    ticket: TradeTicket | LifecycleTicket,
    result: RiskCheckResult,
    explanation: str,
) -> TradeTicket | LifecycleTicket:
    status = TicketStatus.PENDING_PM
    quantity_update: dict[str, Decimal] = {}
    if result.decision == RiskDecision.VETO:
        status = TicketStatus.REJECTED
    elif result.decision == RiskDecision.RESIZE and result.resized_quantity is not None:
        quantity_update["quantity"] = result.resized_quantity
    trace = [
        entry
        if entry.step != DecisionTraceStep.RISK_OFFICER_CHECK
        else DecisionTraceEntry(step=entry.step, detail=explanation)
        for entry in ticket.decision_trace
    ]
    risk_check = result.model_copy(update={"explanation": explanation})
    return ticket.model_copy(
        update={
            "risk_check": risk_check,
            "status": status,
            "decision_trace": trace,
            **quantity_update,
        }
    )


def _assert_ticket_grounded(ticket: TradeTicket | LifecycleTicket) -> None:
    allowed = grounded_values(ticket.cited_tools)
    if isinstance(ticket, TradeTicket):
        texts = (
            ticket.thesis,
            ticket.bull_case,
            ticket.bear_case,
            ticket.invalidation,
            ticket.portfolio_impact,
        )
        extra = [
            ticket.quantity,
            ticket.target_entry,
            ticket.stop_loss,
            ticket.take_profit,
            ticket.confidence,
        ]
        allowed = grounded_values(ticket.cited_tools, extra)
    else:
        texts = (ticket.thesis_review,)
        extra = [value for value in (ticket.quantity, ticket.new_stop) if value is not None]
        allowed = grounded_values(ticket.cited_tools, extra)
    for text in texts:
        assert_numbers_grounded(text, allowed)


def save_entry_journal(
    store: SqliteStore,
    ticket: TradeTicket,
) -> ThesisJournal:
    journal = ThesisJournal(
        fund_id=ticket.fund_id,
        owner_id=ticket.owner_id,
        agent_id=ticket.agent_id,
        ticker=ticket.ticker,
        entry_thesis=ticket.thesis,
        bull_case=ticket.bull_case,
        bear_case=ticket.bear_case,
        invalidation=ticket.invalidation,
    )
    return store.save_thesis_journal(journal)


def cycle_now(now: datetime | None) -> datetime:
    return now or utc_now()
