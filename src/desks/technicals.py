from decimal import Decimal
from math import sqrt

from src.data.models import Bar

ZERO = Decimal("0")
ONE = Decimal("1")


def closes(bars: list[Bar]) -> list[Decimal]:
    return [bar.close for bar in sorted(bars, key=lambda bar: bar.ts)]


def trailing_return(bars: list[Bar], lookback: int = 20) -> Decimal:
    prices = closes(bars)
    if len(prices) < 2:
        return ZERO
    window = prices[-(lookback + 1) :] if len(prices) > lookback else prices
    start = window[0]
    if start <= ZERO:
        return ZERO
    return (window[-1] - start) / start


def realized_volatility(bars: list[Bar], lookback: int = 20) -> Decimal:
    prices = closes(bars)
    window = prices[-(lookback + 1) :] if len(prices) > lookback else prices
    if len(window) < 3:
        return Decimal("0.01")
    returns = [(window[i] - window[i - 1]) / window[i - 1] for i in range(1, len(window))]
    mean = sum(returns, ZERO) / Decimal(len(returns))
    variance = sum((item - mean) ** 2 for item in returns) / Decimal(len(returns))
    vol = Decimal(str(sqrt(float(variance))))
    return vol if vol > ZERO else Decimal("0.01")


def inverse_vol_weights(vols: dict[str, Decimal]) -> dict[str, Decimal]:
    inverses = {
        ticker: ONE / vol if vol > ZERO else ONE / Decimal("0.01") for ticker, vol in vols.items()
    }
    total = sum(inverses.values(), ZERO)
    if total <= ZERO:
        equal = ONE / Decimal(len(vols) or 1)
        return {ticker: equal for ticker in vols}
    return {ticker: value / total for ticker, value in inverses.items()}


def whole_shares(notional: Decimal, price: Decimal) -> Decimal:
    if price <= ZERO or notional <= ZERO:
        return ZERO
    quantity = (notional / price).to_integral_value(rounding="ROUND_DOWN")
    return quantity if quantity > ZERO else ZERO
