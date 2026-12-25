from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError
from src.schemas import (
    AgentDeskConfig,
    AgentRole,
    AutonomyTier,
    ClosedTradeReview,
    FundConfig,
    LedgerEvent,
    LedgerEventType,
    LifecycleAction,
    LifecycleTicket,
    MarketOutlook,
    PMAction,
    PMFeedback,
    PMMode,
    Position,
    ResearchMemo,
    RiskCheckResult,
    RiskDecision,
    TapeState,
    ThesisJournal,
    TicketStatus,
    ToolCitation,
    TradeOutcome,
    TradeSide,
    TradeTicket,
    pending_decision_trace,
)
from src.schemas.common import V1_OWNER_ID
from src.schemas.desk import HoldingHorizon


def _now() -> datetime:
    return datetime.now(UTC)


def _citation() -> ToolCitation:
    return ToolCitation(
        tool_name="market_bars",
        as_of=_now(),
        summary="AAPL last close 190.25 from daily bars",
    )


def _fund(**overrides: object) -> FundConfig:
    payload = {
        "name": "Core Paper Fund",
        "strategy_thesis": "Quality compounders with defined risk",
        "target_return_pct": Decimal("12"),
        "max_gross_exposure": Decimal("1.0"),
        "max_net_exposure": Decimal("1.0"),
        "max_notional_per_trade": Decimal("25000"),
        "max_notional_per_desk": Decimal("50000"),
        "daily_drawdown_kill_switch_pct": Decimal("3"),
        "allowed_asset_classes": ["US Equities"],
    }
    payload.update(overrides)
    return FundConfig.model_validate(payload)


def _desk(fund_id, **overrides: object) -> AgentDeskConfig:
    payload = {
        "fund_id": fund_id,
        "name": "Equities Swing",
        "role": AgentRole.RESEARCH_ANALYST,
        "asset_category": "US Equities",
        "strategy_style": "Momentum",
        "holding_horizon": HoldingHorizon.SWING,
        "risk_appetite": 3,
        "sub_book_budget_pct": Decimal("25"),
        "mandate": "Swing trades in liquid US equities",
    }
    payload.update(overrides)
    return AgentDeskConfig.model_validate(payload)


def _memo(fund_id, agent_id, **overrides: object) -> ResearchMemo:
    payload = {
        "fund_id": fund_id,
        "agent_id": agent_id,
        "ticker": "AAPL",
        "as_of": _now(),
        "thesis": "Breakout continuation above the 50-day average",
        "bull_case": "Volume-backed breakout with supportive tape",
        "bear_case": "Failed breakout if price loses the 50-day average",
        "invalidation": "Daily close below the breakout level",
        "cited_tools": [_citation()],
    }
    payload.update(overrides)
    return ResearchMemo.model_validate(payload)


def _trade(fund_id, agent_id, memo_id, **overrides: object) -> TradeTicket:
    payload = {
        "fund_id": fund_id,
        "agent_id": agent_id,
        "memo_id": memo_id,
        "ticker": "AAPL",
        "side": TradeSide.BUY,
        "quantity": Decimal("10"),
        "target_entry": Decimal("190"),
        "stop_loss": Decimal("180"),
        "take_profit": Decimal("210"),
        "holding_horizon": HoldingHorizon.SWING,
        "thesis": "Breakout continuation above the 50-day average",
        "bull_case": "Volume-backed breakout with supportive tape",
        "bear_case": "Failed breakout if price loses the 50-day average",
        "invalidation": "Daily close below the breakout level",
        "portfolio_impact": "Adds 8% gross exposure in US equities",
        "confidence": Decimal("0.62"),
        "cited_tools": [_citation()],
        "decision_trace": pending_decision_trace(),
        "dedup_key": "test:AAPL:buy",
    }
    payload.update(overrides)
    return TradeTicket.model_validate(payload)


def test_valid_models_construct() -> None:
    fund = _fund()
    desk = _desk(fund.fund_id)
    memo = _memo(fund.fund_id, desk.agent_id)
    trade = _trade(fund.fund_id, desk.agent_id, memo.memo_id)
    lifecycle = LifecycleTicket(
        fund_id=fund.fund_id,
        agent_id=desk.agent_id,
        ticker="AAPL",
        action=LifecycleAction.HOLD,
        thesis_review="Thesis remains intact after the latest close",
        cited_tools=[_citation()],
        decision_trace=pending_decision_trace(),
        dedup_key="test:AAPL:HOLD",
    )
    risk = RiskCheckResult(
        decision=RiskDecision.APPROVE,
        explanation="Trade is inside fund notional and exposure limits",
    )
    deposit = LedgerEvent(
        fund_id=fund.fund_id,
        event_type=LedgerEventType.DEPOSIT,
        cash_amount=Decimal("100000"),
    )
    fill = LedgerEvent(
        fund_id=fund.fund_id,
        event_type=LedgerEventType.FILL,
        cash_amount=Decimal("-1900"),
        ticker="AAPL",
        quantity=Decimal("10"),
        price=Decimal("190"),
        agent_id=desk.agent_id,
        side=TradeSide.BUY,
        idempotency_key="fill-1",
    )
    position = Position(
        fund_id=fund.fund_id,
        agent_id=desk.agent_id,
        ticker="AAPL",
        quantity=Decimal("10"),
        avg_cost=Decimal("190"),
        market_price=Decimal("192"),
        unrealized_pnl=Decimal("20"),
    )
    journal = ThesisJournal(
        fund_id=fund.fund_id,
        agent_id=desk.agent_id,
        ticker="AAPL",
        entry_thesis=trade.thesis,
        bull_case=trade.bull_case,
        bear_case=trade.bear_case,
        invalidation=trade.invalidation,
    )
    feedback = PMFeedback(
        fund_id=fund.fund_id,
        ticket_id=trade.ticket_id,
        agent_id=desk.agent_id,
        action=PMAction.APPROVE,
        note="Size is acceptable",
    )

    assert fund.owner_id == V1_OWNER_ID
    assert fund.autonomy_tier == AutonomyTier.TIER_1_FULL_APPROVAL
    assert fund.pm_mode == PMMode.STANDARD
    assert desk.owner_id == V1_OWNER_ID
    assert memo.cited_tools
    assert trade.status == TicketStatus.PENDING_RISK
    assert lifecycle.action == LifecycleAction.HOLD
    assert risk.decision == RiskDecision.APPROVE
    assert deposit.event_type == LedgerEventType.DEPOSIT
    assert fill.ticker == "AAPL"
    assert position.quantity == Decimal("10")
    assert journal.invalidation
    assert feedback.action == PMAction.APPROVE
    review = ClosedTradeReview(
        fund_id=fund.fund_id,
        agent_id=desk.agent_id,
        ticker="aapl",
        entry_thesis=trade.thesis,
        bull_case=trade.bull_case,
        bear_case=trade.bear_case,
        invalidation=trade.invalidation,
        outcome=TradeOutcome.LOSS,
        realized_pnl=Decimal("-120"),
        exit_reason="Stop hit after the breakout failed",
        lesson="Do not add after a failed breakout",
    )
    assert review.ticker == "AAPL"


def test_missing_fund_id_or_owner_id_fails() -> None:
    with pytest.raises(ValidationError):
        AgentDeskConfig.model_validate(
            {
                "owner_id": V1_OWNER_ID,
                "name": "Equities Swing",
                "role": AgentRole.RESEARCH_ANALYST,
                "asset_category": "US Equities",
                "strategy_style": "Momentum",
                "holding_horizon": HoldingHorizon.SWING,
                "risk_appetite": 3,
                "sub_book_budget_pct": Decimal("25"),
                "mandate": "Swing trades in liquid US equities",
            }
        )

    fund = _fund()
    with pytest.raises(ValidationError):
        ResearchMemo.model_validate(
            {
                "fund_id": fund.fund_id,
                "owner_id": "",
                "agent_id": uuid4(),
                "ticker": "AAPL",
                "as_of": _now(),
                "thesis": "Breakout continuation",
                "bull_case": "Volume-backed breakout",
                "bear_case": "Failed breakout",
                "invalidation": "Close below breakout",
                "cited_tools": [_citation()],
            }
        )


@pytest.mark.parametrize("missing_field", ["bull_case", "bear_case", "invalidation", "cited_tools"])
def test_research_memo_requires_debate_and_citations(missing_field: str) -> None:
    fund = _fund()
    desk = _desk(fund.fund_id)
    payload = _memo(fund.fund_id, desk.agent_id).model_dump()
    if missing_field == "cited_tools":
        payload[missing_field] = []
    else:
        payload[missing_field] = ""

    with pytest.raises(ValidationError):
        ResearchMemo.model_validate(payload)


@pytest.mark.parametrize("risk_appetite", [0, 6])
def test_risk_appetite_must_be_between_1_and_5(risk_appetite: int) -> None:
    fund = _fund()
    with pytest.raises(ValidationError):
        _desk(fund.fund_id, risk_appetite=risk_appetite)


def test_lifecycle_ticket_action_rules() -> None:
    fund = _fund()
    desk = _desk(fund.fund_id)
    base = {
        "fund_id": fund.fund_id,
        "agent_id": desk.agent_id,
        "ticker": "AAPL",
        "thesis_review": "Need to resize or update the stop",
        "cited_tools": [_citation()],
        "decision_trace": pending_decision_trace(),
        "dedup_key": "test:AAPL:lifecycle",
    }

    with pytest.raises(ValidationError):
        LifecycleTicket.model_validate({**base, "action": LifecycleAction.TRIM})
    with pytest.raises(ValidationError):
        LifecycleTicket.model_validate({**base, "action": LifecycleAction.ADD})
    with pytest.raises(ValidationError):
        LifecycleTicket.model_validate({**base, "action": LifecycleAction.ADJUST_STOP})

    trim = LifecycleTicket.model_validate(
        {**base, "action": LifecycleAction.TRIM, "quantity": Decimal("4")}
    )
    adjusted = LifecycleTicket.model_validate(
        {**base, "action": LifecycleAction.ADJUST_STOP, "new_stop": Decimal("185")}
    )
    assert trim.quantity == Decimal("4")
    assert adjusted.new_stop == Decimal("185")


def test_closed_trade_review_requires_lesson_and_outcome() -> None:
    fund = _fund()
    desk = _desk(fund.fund_id)
    with pytest.raises(ValidationError):
        ClosedTradeReview(
            fund_id=fund.fund_id,
            agent_id=desk.agent_id,
            ticker="AAPL",
            entry_thesis="Breakout continuation",
            bull_case="Volume supports the move",
            bear_case="Failed breakout risk",
            invalidation="Close below support",
            outcome=TradeOutcome.WIN,
            realized_pnl=Decimal("40"),
            exit_reason="Target reached",
            lesson="",
        )


def test_resize_requires_quantity() -> None:
    with pytest.raises(ValidationError):
        RiskCheckResult(
            decision=RiskDecision.RESIZE,
            explanation="Notional exceeds the per-trade cap",
        )

    resized = RiskCheckResult(
        decision=RiskDecision.RESIZE,
        explanation="Notional exceeds the per-trade cap",
        resized_quantity=Decimal("5"),
    )
    assert resized.resized_quantity == Decimal("5")

    fund = _fund()
    with pytest.raises(ValidationError):
        PMFeedback(
            fund_id=fund.fund_id,
            ticket_id=uuid4(),
            agent_id=uuid4(),
            action=PMAction.RESIZE_AND_APPROVE,
        )


def test_fill_requires_trade_fields() -> None:
    fund = _fund()
    desk = _desk(fund.fund_id)
    with pytest.raises(ValidationError):
        LedgerEvent(
            fund_id=fund.fund_id,
            event_type=LedgerEventType.FILL,
            cash_amount=Decimal("-1900"),
        )
    with pytest.raises(ValidationError):
        LedgerEvent(
            fund_id=fund.fund_id,
            event_type=LedgerEventType.FILL,
            cash_amount=Decimal("-1900"),
            ticker="AAPL",
            quantity=Decimal("10"),
            price=Decimal("190"),
        )
    with pytest.raises(ValidationError):
        LedgerEvent(
            fund_id=fund.fund_id,
            event_type=LedgerEventType.FILL,
            cash_amount=Decimal("-1800"),
            ticker="AAPL",
            quantity=Decimal("10"),
            price=Decimal("190"),
            agent_id=desk.agent_id,
            side=TradeSide.BUY,
        )


def test_fee_and_dividend_cash_signs() -> None:
    fund = _fund()
    with pytest.raises(ValidationError):
        LedgerEvent(
            fund_id=fund.fund_id,
            event_type=LedgerEventType.FEE,
            cash_amount=Decimal("5"),
        )
    with pytest.raises(ValidationError):
        LedgerEvent(
            fund_id=fund.fund_id,
            event_type=LedgerEventType.DIVIDEND,
            cash_amount=Decimal("-5"),
        )

    fee = LedgerEvent(
        fund_id=fund.fund_id,
        event_type=LedgerEventType.FEE,
        cash_amount=Decimal("-5"),
    )
    dividend = LedgerEvent(
        fund_id=fund.fund_id,
        event_type=LedgerEventType.DIVIDEND,
        cash_amount=Decimal("12"),
        ticker="AAPL",
    )
    assert fee.cash_amount == Decimal("-5")
    assert dividend.cash_amount == Decimal("12")


def test_ledger_event_is_immutable() -> None:
    fund = _fund()
    event = LedgerEvent(
        fund_id=fund.fund_id,
        event_type=LedgerEventType.DEPOSIT,
        cash_amount=Decimal("100000"),
    )

    with pytest.raises(ValidationError):
        event.cash_amount = Decimal("1")


def test_ticket_requires_decision_trace_and_dedup_key() -> None:
    fund = _fund()
    desk = _desk(fund.fund_id)
    memo = _memo(fund.fund_id, desk.agent_id)
    payload = _trade(fund.fund_id, desk.agent_id, memo.memo_id).model_dump()
    payload.pop("decision_trace")
    with pytest.raises(ValidationError):
        TradeTicket.model_validate(payload)
    payload = _trade(fund.fund_id, desk.agent_id, memo.memo_id).model_dump()
    payload["dedup_key"] = ""
    with pytest.raises(ValidationError):
        TradeTicket.model_validate(payload)


def test_market_outlook_requires_citations_and_uppercases_watchlist() -> None:
    fund = _fund()
    desk = _desk(fund.fund_id)
    outlook = MarketOutlook(
        fund_id=fund.fund_id,
        agent_id=desk.agent_id,
        tape=TapeState.MIXED,
        relative_strength_notes="SPY is mixed versus QQQ on daily bars",
        watchlist=["spy", "qqq"],
        cited_tools=[_citation()],
        changed_since_last="Initial outlook",
    )
    assert outlook.watchlist == ["SPY", "QQQ"]
    with pytest.raises(ValidationError):
        MarketOutlook(
            fund_id=fund.fund_id,
            agent_id=desk.agent_id,
            tape=TapeState.MIXED,
            relative_strength_notes="Missing citations",
            cited_tools=[],
            changed_since_last="Initial outlook",
        )


def test_default_autonomy_tier() -> None:
    fund = _fund()
    assert fund.autonomy_tier == AutonomyTier.TIER_1_FULL_APPROVAL


@pytest.mark.parametrize("pm_mode", [PMMode.APPRENTICE, PMMode.STANDARD, PMMode.VETERAN])
def test_pm_mode_does_not_change_ticket_or_memo_shape(pm_mode: PMMode) -> None:
    fund = _fund(pm_mode=pm_mode)
    desk = _desk(fund.fund_id)
    memo = _memo(fund.fund_id, desk.agent_id)
    trade = _trade(fund.fund_id, desk.agent_id, memo.memo_id)

    assert fund.pm_mode == pm_mode
    assert set(memo.model_dump()) == set(_memo(fund.fund_id, desk.agent_id).model_dump())
    assert "thesis" in trade.model_dump()
    assert "bull_case" in trade.model_dump()
    assert "bear_case" in trade.model_dump()
    assert "invalidation" in trade.model_dump()
    assert trade.dedup_key
    assert [entry.step.value for entry in trade.decision_trace] == [
        "Data Pulled",
        "Bull Case",
        "Bear Case",
        "AI PM Synthesis",
        "Risk Officer Check",
        "PM Action",
    ]
