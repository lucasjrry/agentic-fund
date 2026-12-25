from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from src.schemas.outlook import TapeState
from src.schemas.research import ToolCitation
from src.schemas.tickets import RiskCheckResult


@dataclass(frozen=True)
class ResearchFacts:
    ticker: str
    price: Decimal
    trailing_return: Decimal
    volatility: Decimal
    news_headlines: tuple[str, ...] = ()
    earnings_dates: tuple[str, ...] = ()
    lessons: tuple[str, ...] = ()
    citations: tuple[ToolCitation, ...] = ()


@dataclass(frozen=True)
class OutlookFacts:
    proxy_returns: dict[str, Decimal] = field(default_factory=dict)
    citations: tuple[ToolCitation, ...] = ()
    previous_tape: TapeState | None = None


@dataclass(frozen=True)
class MemoNarrative:
    thesis: str
    bull_case: str
    bear_case: str
    invalidation: str


@dataclass(frozen=True)
class OutlookNarrative:
    tape: TapeState
    areas_of_interest: tuple[str, ...]
    areas_to_deemphasize: tuple[str, ...]
    relative_strength_notes: str
    watchlist: tuple[str, ...]
    changed_since_last: str


class Reasoner(Protocol):
    def research_memo(self, facts: ResearchFacts) -> MemoNarrative: ...

    def market_outlook(self, facts: OutlookFacts) -> OutlookNarrative: ...

    def pm_synthesis(self, facts: ResearchFacts, memo: MemoNarrative) -> str: ...

    def risk_explanation(self, result: RiskCheckResult) -> str: ...


class FakeReasoner:
    """Deterministic narrative writer. Numbers come only from supplied facts."""

    def research_memo(self, facts: ResearchFacts) -> MemoNarrative:
        headline = facts.news_headlines[0] if facts.news_headlines else "no fresh headline"
        earnings = facts.earnings_dates[0] if facts.earnings_dates else "no nearby earnings date"
        lesson = facts.lessons[0] if facts.lessons else "no prior lesson"
        return MemoNarrative(
            thesis=(
                f"{facts.ticker} last price {facts.price} with trailing return "
                f"{facts.trailing_return}"
            ),
            bull_case=(
                f"Bull case: {facts.ticker} holds {facts.price} while news says {headline}. "
                f"Prior lesson: {lesson}"
            ),
            bear_case=(f"Bear case: {facts.ticker} volatility {facts.volatility} and {earnings}"),
            invalidation=f"Daily close back through {facts.price} against the pitch",
        )

    def market_outlook(self, facts: OutlookFacts) -> OutlookNarrative:
        ranked = sorted(facts.proxy_returns.items(), key=lambda item: item[1], reverse=True)
        leaders = tuple(ticker for ticker, _ in ranked[:3]) or ("SPY",)
        laggards = tuple(ticker for ticker, _ in ranked[-2:]) if ranked else ("IWM",)
        spy_return = facts.proxy_returns.get("SPY", Decimal("0"))
        if spy_return > Decimal("0.01"):
            tape = TapeState.CONSTRUCTIVE
        elif spy_return < Decimal("-0.01"):
            tape = TapeState.DEFENSIVE
        else:
            tape = TapeState.MIXED
        changed = (
            "Initial outlook"
            if facts.previous_tape is None
            else f"Tape moved from {facts.previous_tape} to {tape}"
        )
        notes = ", ".join(f"{ticker} return {ret}" for ticker, ret in ranked) or "no proxy returns"
        return OutlookNarrative(
            tape=tape,
            areas_of_interest=leaders,
            areas_to_deemphasize=laggards,
            relative_strength_notes=notes,
            watchlist=leaders,
            changed_since_last=changed,
        )

    def pm_synthesis(self, facts: ResearchFacts, memo: MemoNarrative) -> str:
        lesson = facts.lessons[0] if facts.lessons else "no prior lesson"
        return (
            f"PM synthesis for {facts.ticker} at {facts.price}: {memo.thesis}. "
            f"Prior lesson: {lesson}"
        )

    def risk_explanation(self, result: RiskCheckResult) -> str:
        return result.explanation
