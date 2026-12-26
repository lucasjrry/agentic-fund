from datetime import datetime, timedelta
from decimal import Decimal

from src.data.models import Bar, BarTimeframe, EarningsEvent, NewsItem, Snapshot
from src.data.protocol import MarketDataProvider
from src.desks.reasoner import OutlookFacts, ResearchFacts
from src.desks.technicals import realized_volatility, trailing_return
from src.schemas.outlook import TapeState
from src.schemas.research import ToolCitation

OUTLOOK_PROXIES = ("SPY", "QQQ", "IWM", "XLK", "XLF", "XLE", "XLV", "XLI")
BAR_LOOKBACK = timedelta(days=365)
NEWS_LOOKBACK = timedelta(days=90)
EARNINGS_LOOKBACK = timedelta(days=365)


def pull_research_facts(
    market_data: MarketDataProvider,
    ticker: str,
    now: datetime,
) -> tuple[ResearchFacts, Snapshot, list[Bar], list[NewsItem], list[EarningsEvent]]:
    snapshot = market_data.get_snapshot(ticker)
    bars = market_data.get_bars(ticker, BarTimeframe.DAY_1, now - BAR_LOOKBACK, now)
    news = market_data.get_news(ticker, now - NEWS_LOOKBACK, now)
    earnings = market_data.get_earnings(ticker, now - EARNINGS_LOOKBACK, now)
    citations = (
        ToolCitation(
            tool_name="get_snapshot",
            as_of=snapshot.as_of,
            summary=f"{ticker} snapshot price {snapshot.price}",
        ),
        ToolCitation(
            tool_name="get_bars",
            as_of=now,
            summary=(
                f"{ticker} daily bars {len(bars)} trailing return {trailing_return(bars)} "
                f"volatility {realized_volatility(bars)}"
            ),
        ),
        ToolCitation(
            tool_name="get_news",
            as_of=now,
            summary=(
                f"{ticker} news count {len(news)}"
                + (f" headline {news[0].headline}" if news else "")
            ),
        ),
        ToolCitation(
            tool_name="get_earnings",
            as_of=now,
            summary=(
                f"{ticker} earnings count {len(earnings)}"
                + (
                    " dates " + ",".join(event.report_date.isoformat() for event in earnings)
                    if earnings
                    else ""
                )
            ),
        ),
    )
    facts = ResearchFacts(
        ticker=ticker,
        price=snapshot.price,
        trailing_return=trailing_return(bars),
        volatility=realized_volatility(bars),
        news_headlines=tuple(item.headline for item in news),
        earnings_dates=tuple(event.report_date.isoformat() for event in earnings),
        citations=citations,
    )
    return facts, snapshot, bars, news, earnings


def pull_outlook_facts(
    market_data: MarketDataProvider,
    now: datetime,
    previous_tape: TapeState | None,
) -> OutlookFacts:
    proxy_returns: dict[str, Decimal] = {}
    citations: list[ToolCitation] = []
    for ticker in OUTLOOK_PROXIES:
        bars = market_data.get_bars(ticker, BarTimeframe.DAY_1, now - BAR_LOOKBACK, now)
        ret = trailing_return(bars)
        proxy_returns[ticker] = ret
        citations.append(
            ToolCitation(
                tool_name="get_bars",
                as_of=now,
                summary=f"{ticker} trailing return {ret}",
            )
        )
    return OutlookFacts(
        proxy_returns=proxy_returns,
        citations=tuple(citations),
        previous_tape=previous_tape,
    )
