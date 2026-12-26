from decimal import Decimal
from pathlib import Path

import pytest
from src.desks.equities_swing import run_equities_swing
from src.desks.reasoner import FakeReasoner
from src.desks.runner import run_desk_cycle
from src.execution.mock_adapter import MockBrokerAdapter
from src.memory.errors import StoreError
from src.memory.feedback import record_pm_action
from src.orchestration.autonomy import route_ticket
from src.orchestration.cycles import run_gated_desk_cycle, run_pre_market_cycle
from src.orchestration.execute import execute_approved_ticket
from src.orchestration.resume import resume_ticket
from src.orchestration.session import end_session, start_session
from src.schemas import (
    AutonomyTier,
    LedgerEventType,
    LifecycleAction,
    PMAction,
    RunPolicy,
    TicketStatus,
)
from src.schemas.common import V1_OWNER_ID
from src.schemas.desk import HoldingHorizon
from src.schemas.tickets import (
    LifecycleTicket,
    RiskCheckResult,
    RiskDecision,
    pending_decision_trace,
)
from tests.test_desks import NOW, _account, _provider, _store_with_desk
from tests.test_schemas import _citation


def _broker(price: str = "124") -> MockBrokerAdapter:
    mark = Decimal(price)
    return MockBrokerAdapter(
        user_id=V1_OWNER_ID,
        cash=Decimal("100000"),
        marks={"AAPL": mark, "SPY": Decimal("100"), "QQQ": Decimal("80")},
    )


def _marks(price: str = "124") -> dict[str, Decimal]:
    return {"AAPL": Decimal(price), "SPY": Decimal("100"), "QQQ": Decimal("80")}


def _pending_swing(tmp_path, *, tier: AutonomyTier = AutonomyTier.TIER_1_FULL_APPROVAL):
    store, fund, desk = _store_with_desk(tmp_path, horizon=HoldingHorizon.SWING, style="Momentum")
    if tier != AutonomyTier.TIER_1_FULL_APPROVAL:
        fund = fund.model_copy(update={"autonomy_tier": tier})
        store.update_fund(fund)
    result = run_equities_swing(
        store,
        _provider({"AAPL": "100"}),
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        now=NOW,
    )
    return store, fund, desk, result


def test_tier1_pauses_and_does_not_submit(tmp_path) -> None:
    store, fund, desk, result = _pending_swing(tmp_path)
    broker = _broker()
    assert result.ticket is not None
    assert result.ticket.status == TicketStatus.PENDING_PM
    with pytest.raises(StoreError, match="approved"):
        execute_approved_ticket(
            store,
            broker,
            result.ticket,
            account_id=broker.account_id,
            user_id=broker.user_id,
            marks=_marks(),
        )
    assert store.positions(fund.fund_id, fund.owner_id) == []


def test_tier1_approve_then_execute_posts_one_fill(tmp_path) -> None:
    store, fund, desk, result = _pending_swing(tmp_path)
    broker = _broker()
    assert result.ticket is not None
    executed = resume_ticket(
        store,
        broker,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        ticket_id=result.ticket.ticket_id,
        action=PMAction.APPROVE,
        account_id=broker.account_id,
        user_id=broker.user_id,
        marks=_marks(str(result.ticket.target_entry)),
    )
    fills = [
        event
        for event in store.list_ledger_events(fund.fund_id, fund.owner_id)
        if event.event_type == LedgerEventType.FILL
    ]
    assert executed.status == TicketStatus.EXECUTED
    assert len(fills) == 1
    again = execute_approved_ticket(
        store,
        broker,
        executed,
        account_id=broker.account_id,
        user_id=broker.user_id,
        marks=_marks(str(result.ticket.target_entry)),
    )
    fills_after = [
        event
        for event in store.list_ledger_events(fund.fund_id, fund.owner_id)
        if event.event_type == LedgerEventType.FILL
    ]
    assert again.status == TicketStatus.EXECUTED
    assert len(fills_after) == 1


def test_tier2_escalates_new_ticker_and_auto_executes_small_add(tmp_path) -> None:
    store, fund, desk, result = _pending_swing(tmp_path, tier=AutonomyTier.TIER_2_GUARDRAILED_AUTO)
    assert result.ticket is not None
    assert result.ticket.status == TicketStatus.PENDING_PM

    broker = _broker(str(result.ticket.target_entry))
    filled = resume_ticket(
        store,
        broker,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        ticket_id=result.ticket.ticket_id,
        action=PMAction.APPROVE,
        account_id=broker.account_id,
        user_id=broker.user_id,
        marks=_marks(str(result.ticket.target_entry)),
    )
    assert filled.status == TicketStatus.EXECUTED

    add = LifecycleTicket(
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        ticker="AAPL",
        action=LifecycleAction.ADD,
        quantity=Decimal("1"),
        thesis_review="Add one share after the starter fill",
        cited_tools=[
            _citation(),
            _citation().model_copy(
                update={
                    "tool_name": "get_snapshot",
                    "summary": f"AAPL snapshot price {result.ticket.target_entry}",
                }
            ),
        ],
        decision_trace=pending_decision_trace(),
        dedup_key="equities_swing:AAPL:ADD",
        status=TicketStatus.PENDING_PM,
        risk_check=RiskCheckResult(
            decision=RiskDecision.APPROVE,
            explanation="Small add stays inside desk limits",
        ),
    )
    store.save_lifecycle_ticket(add)
    routed = route_ticket(store, add, mark=result.ticket.target_entry)
    assert routed.status == TicketStatus.APPROVED
    executed = execute_approved_ticket(
        store,
        broker,
        routed,
        account_id=broker.account_id,
        user_id=broker.user_id,
        marks=_marks(str(result.ticket.target_entry)),
    )
    assert executed.status == TicketStatus.EXECUTED


def test_tier3_executes_after_risk_and_kill_switch_still_vetoes(tmp_path) -> None:
    store, fund, desk, result = _pending_swing(tmp_path, tier=AutonomyTier.TIER_3_FULL_AUTONOMY)
    assert result.ticket is not None
    assert result.ticket.status == TicketStatus.APPROVED
    broker = _broker(str(result.ticket.target_entry))
    executed = execute_approved_ticket(
        store,
        broker,
        result.ticket,
        account_id=broker.account_id,
        user_id=broker.user_id,
        marks=_marks(str(result.ticket.target_entry)),
    )
    assert executed.status == TicketStatus.EXECUTED

    kill_dir = tmp_path / "kill"
    kill_dir.mkdir()
    blocked_store, blocked_fund, blocked_desk = _store_with_desk(
        kill_dir, horizon=HoldingHorizon.SWING, style="Momentum"
    )
    blocked_fund = blocked_fund.model_copy(
        update={"autonomy_tier": AutonomyTier.TIER_3_FULL_AUTONOMY}
    )
    blocked_store.update_fund(blocked_fund)
    vetoed = run_equities_swing(
        blocked_store,
        _provider({"AAPL": "100"}),
        FakeReasoner(),
        _account(),
        fund_id=blocked_fund.fund_id,
        owner_id=blocked_fund.owner_id,
        agent_id=blocked_desk.agent_id,
        daily_pnl_pct=Decimal("-3"),
        now=NOW,
    )
    assert vetoed.ticket is not None
    assert vetoed.ticket.status == TicketStatus.REJECTED


def test_hold_does_not_call_broker(tmp_path) -> None:
    store, fund, desk, result = _pending_swing(tmp_path)
    broker = _broker()
    assert result.ticket is not None
    resume_ticket(
        store,
        broker,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        ticket_id=result.ticket.ticket_id,
        action=PMAction.APPROVE,
        account_id=broker.account_id,
        user_id=broker.user_id,
        marks=_marks(str(result.ticket.target_entry)),
    )
    hold = LifecycleTicket(
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        ticker="AAPL",
        action=LifecycleAction.HOLD,
        thesis_review="Thesis remains intact after the latest close",
        cited_tools=[_citation()],
        decision_trace=pending_decision_trace(),
        dedup_key="equities_swing:AAPL:HOLD",
        status=TicketStatus.APPROVED,
        risk_check=RiskCheckResult(
            decision=RiskDecision.APPROVE,
            explanation="HOLD does not change risk",
        ),
    )
    store.save_lifecycle_ticket(hold)
    executed = execute_approved_ticket(
        store,
        broker,
        hold,
        account_id=broker.account_id,
        user_id=broker.user_id,
        marks=_marks(str(result.ticket.target_entry)),
    )
    assert executed.status == TicketStatus.EXECUTED
    snapshot = broker.get_account_snapshot(account_id=broker.account_id, user_id=broker.user_id)
    hold_orders = [
        order
        for order in snapshot.open_orders
        if order.ticker == "AAPL" and order.side.value == "buy"
    ]
    assert hold_orders == []


def test_session_only_stops_and_always_on_continues(tmp_path) -> None:
    store, fund, desk = _store_with_desk(tmp_path, horizon=HoldingHorizon.SWING, style="Momentum")
    provider = _provider({"AAPL": "100"})
    first = run_gated_desk_cycle(
        store,
        provider,
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        now=NOW,
    )
    assert first.outlook.cited_tools
    end_session(store, fund.owner_id)
    paused = run_desk_cycle(
        store,
        provider,
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        now=NOW,
    )
    assert paused.skipped_reason == "session closed"

    always = desk.model_copy(update={"run_policy": RunPolicy.ALWAYS_ON})
    store.save_agent(always)
    continued = run_pre_market_cycle(
        store,
        provider,
        FakeReasoner(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=always.agent_id,
        now=NOW,
    )
    assert continued is not None
    start_session(store, fund.owner_id)


def test_desks_do_not_import_broker_keys() -> None:
    desks = Path("src/desks")
    for path in desks.glob("*.py"):
        text = path.read_text()
        assert "ALPACA_API_KEY" not in text
        assert "BrokerAdapter" not in text
        assert "broker_from_env" not in text


def test_record_pm_action_can_resume_into_execute(tmp_path) -> None:
    store, fund, desk, result = _pending_swing(tmp_path)
    broker = _broker()
    assert result.ticket is not None
    _feedback, executed = record_pm_action(
        store,
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        ticket_id=result.ticket.ticket_id,
        action=PMAction.APPROVE,
        broker=broker,
        account_id=broker.account_id,
        user_id=broker.user_id,
        marks=_marks(str(result.ticket.target_entry)),
    )
    assert executed.status == TicketStatus.EXECUTED
