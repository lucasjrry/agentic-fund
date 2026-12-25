from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from src.data.mock_provider import MockMarketDataProvider, sample_snapshot
from src.data.models import Bar, BarTimeframe, MarketFeed, NewsItem
from src.desks.equities_swing import run_equities_swing
from src.desks.facts import OUTLOOK_PROXIES
from src.desks.grounding import GroundingError, assert_numbers_grounded
from src.desks.reasoner import FakeReasoner
from src.desks.runner import run_desk_cycle
from src.firm.workspace_snapshot import AccountSnapshot
from src.memory.store import SqliteStore
from src.schemas import (
    AgentRole,
    LedgerEvent,
    LedgerEventType,
    LifecycleAction,
    ResearchMemo,
    TicketStatus,
    TradeSide,
)
from src.schemas.common import V1_OWNER_ID
from src.schemas.desk import HoldingHorizon
from tests.test_schemas import _citation, _desk, _fund

NOW = datetime(2026, 12, 24, 18, 0, tzinfo=UTC)


def _bar(ticker: str, close: str, days_ago: int) -> Bar:
    price = Decimal(close)
    ts = NOW - timedelta(days=days_ago)
    return Bar(
        ticker=ticker,
        timeframe=BarTimeframe.DAY_1,
        ts=ts,
        open=price,
        high=price,
        low=price,
        close=price,
        volume=Decimal("1000000"),
        source="mock",
        feed=MarketFeed.MOCK,
        as_of=NOW,
    )


def _rising_bars(ticker: str, start: str = "100") -> list[Bar]:
    bars = []
    price = Decimal(start)
    for days_ago in range(25, 0, -1):
        bars.append(_bar(ticker, str(price), days_ago))
        price += Decimal("1")
    return bars


def _flat_bars(ticker: str, price: str = "100") -> list[Bar]:
    return [_bar(ticker, price, days_ago) for days_ago in range(25, 0, -1)]


def _news(ticker: str) -> NewsItem:
    return NewsItem(
        ticker=ticker,
        headline=f"{ticker} holds bid into the close",
        summary="Tape remains orderly",
        publisher="Mock Wire",
        published_at=NOW - timedelta(hours=2),
        source="mock",
        feed=MarketFeed.MOCK,
        as_of=NOW,
    )


def _provider(tickers: dict[str, str], *, rising: bool = True) -> MockMarketDataProvider:
    bars = {}
    snapshots = {}
    news = {}
    for ticker, price in tickers.items():
        bars[ticker] = _rising_bars(ticker, price) if rising else _flat_bars(ticker, price)
        last = bars[ticker][-1].close
        snapshots[ticker] = sample_snapshot(ticker, str(last))
        news[ticker] = [_news(ticker)]
    for proxy in OUTLOOK_PROXIES:
        if proxy not in bars:
            bars[proxy] = _rising_bars(proxy, "100")
            snapshots[proxy] = sample_snapshot(proxy, str(bars[proxy][-1].close))
            news[proxy] = [_news(proxy)]
    return MockMarketDataProvider(bars=bars, snapshots=snapshots, news=news)


def _account() -> AccountSnapshot:
    return AccountSnapshot(
        owner_id=V1_OWNER_ID,
        account_id="paper-account",
        cash=Decimal("100000"),
        buying_power=Decimal("100000"),
        open_orders=[],
    )


def _store_with_desk(tmp_path, *, horizon: HoldingHorizon, style: str):
    store = SqliteStore(tmp_path / "fund.db")
    fund = _fund(allowed_asset_classes=["US Equities"])
    store.create_fund(fund, Decimal("100000"))
    desk = _desk(
        fund.fund_id,
        role=AgentRole.PORTFOLIO_MANAGER,
        holding_horizon=horizon,
        strategy_style=style,
        asset_category="US Equities",
        sub_book_budget_pct=Decimal("50"),
    )
    store.save_agent(desk)
    return store, fund, desk


def test_memo_without_bull_or_bear_is_rejected() -> None:
    fund = _fund()
    desk = _desk(fund.fund_id)
    with pytest.raises(ValidationError):
        ResearchMemo(
            fund_id=fund.fund_id,
            agent_id=desk.agent_id,
            ticker="AAPL",
            as_of=NOW,
            thesis="Incomplete debate",
            bull_case="",
            bear_case="Bear remains",
            invalidation="Close below support",
            cited_tools=[_citation()],
        )


def test_ungrounded_numeric_claim_is_rejected() -> None:
    with pytest.raises(GroundingError, match="999"):
        assert_numbers_grounded("price is 999", {"190.25"})


def test_swing_pipeline_persists_memo_outlook_and_pending_pm(tmp_path) -> None:
    store, fund, desk = _store_with_desk(tmp_path, horizon=HoldingHorizon.SWING, style="Momentum")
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

    assert result.memo is not None
    assert result.outlook.watchlist
    assert result.ticket is not None
    assert result.ticket.status == TicketStatus.PENDING_PM
    assert result.ticket.dedup_key == "equities_swing:AAPL:buy"
    assert store.get_memo(fund.fund_id, fund.owner_id, result.memo.memo_id) == result.memo
    assert store.get_market_outlook(fund.fund_id, fund.owner_id, desk.agent_id) == result.outlook
    saved = store.get_trade_ticket(fund.fund_id, fund.owner_id, result.ticket.ticket_id)
    assert saved is not None
    assert saved.status == TicketStatus.PENDING_PM
    assert saved.status != TicketStatus.APPROVED


def test_risk_veto_does_not_approve_ticket(tmp_path) -> None:
    store, fund, desk = _store_with_desk(tmp_path, horizon=HoldingHorizon.SWING, style="Momentum")
    result = run_equities_swing(
        store,
        _provider({"AAPL": "100"}),
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        daily_pnl_pct=Decimal("-3"),
        now=NOW,
    )

    assert result.ticket is not None
    assert result.ticket.status == TicketStatus.REJECTED
    assert result.ticket.risk_check is not None
    assert result.ticket.status != TicketStatus.PENDING_PM


def test_workspace_wrapper_vetoes_opposite_side_conflict(tmp_path) -> None:
    store, fund, desk = _store_with_desk(tmp_path, horizon=HoldingHorizon.SWING, style="Momentum")
    other = _fund(name="Other Fund")
    store.create_fund(other, Decimal("50000"))
    other_desk = _desk(other.fund_id, role=AgentRole.PORTFOLIO_MANAGER)
    store.save_agent(other_desk)
    from tests.test_schemas import _memo, _trade

    memo = _memo(other.fund_id, other_desk.agent_id)
    store.save_memo(memo)
    pending_sell = _trade(
        other.fund_id,
        other_desk.agent_id,
        memo.memo_id,
        side=TradeSide.SELL,
        status=TicketStatus.PENDING_PM,
        dedup_key="other:AAPL:sell",
    )
    store.save_trade_ticket(pending_sell)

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

    assert result.ticket is not None
    assert result.ticket.status == TicketStatus.REJECTED
    assert "opposite-side" in result.ticket.risk_check.explanation


def test_duplicate_dedup_key_inside_cooldown_is_skipped(tmp_path) -> None:
    store, fund, desk = _store_with_desk(tmp_path, horizon=HoldingHorizon.SWING, style="Momentum")
    provider = _provider({"AAPL": "100"})
    first = run_equities_swing(
        store,
        provider,
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        now=NOW,
    )
    second = run_equities_swing(
        store,
        provider,
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        now=NOW + timedelta(hours=1),
    )

    assert first.ticket is not None
    assert second.ticket is None
    assert second.skipped_reason == "cooldown"


def test_core_rebalancer_sizes_from_inverse_vol_and_drift(tmp_path) -> None:
    store, fund, desk = _store_with_desk(
        tmp_path, horizon=HoldingHorizon.CORE, style="Risk-Optimal Rebalancing"
    )
    result = run_desk_cycle(
        store,
        _provider({"SPY": "100", "QQQ": "80"}),
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        now=NOW,
    )

    assert result.ticket is not None
    assert result.ticket.dedup_key.startswith("core_rebalancer:")
    assert result.ticket.quantity > 0
    assert result.ticket.status == TicketStatus.PENDING_PM
    assert result.ticket.cited_tools


def test_swing_lifecycle_uses_tool_marks(tmp_path) -> None:
    store, fund, desk = _store_with_desk(tmp_path, horizon=HoldingHorizon.SWING, style="Momentum")
    store.append_ledger_event(
        LedgerEvent(
            fund_id=fund.fund_id,
            owner_id=fund.owner_id,
            event_type=LedgerEventType.FILL,
            cash_amount=Decimal("-1000"),
            ticker="AAPL",
            quantity=Decimal("10"),
            price=Decimal("100"),
            agent_id=desk.agent_id,
            side=TradeSide.BUY,
            idempotency_key="fill-aapl",
        )
    )
    result = run_equities_swing(
        store,
        _provider({"AAPL": "100"}, rising=False),
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        now=NOW,
    )

    assert result.ticket is not None
    assert result.ticket.action in {
        LifecycleAction.HOLD,
        LifecycleAction.TRIM,
        LifecycleAction.ADD,
        LifecycleAction.ADJUST_STOP,
        LifecycleAction.CLOSE,
    }
    assert "100" in result.ticket.thesis_review
    assert result.ticket.status == TicketStatus.PENDING_PM
    assert any(item.tool_name == "get_snapshot" for item in result.ticket.cited_tools)


def test_fake_reasoner_needs_no_network(tmp_path) -> None:
    store, fund, desk = _store_with_desk(tmp_path, horizon=HoldingHorizon.SWING, style="Momentum")
    result = run_desk_cycle(
        store,
        _provider({"AAPL": "100"}),
        FakeReasoner(),
        _account(),
        fund_id=fund.fund_id,
        owner_id=fund.owner_id,
        agent_id=desk.agent_id,
        now=NOW,
    )
    assert result.outlook.cited_tools
