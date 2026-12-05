"""Example strategies behind one interface.

These are fixed textbook rules for the public showcase. They are not fitted,
they are not a recommendation, and they stand in for a private research rule
that is not published here. `target` receives a prefix of completed closes
and never the execution session's price.
"""

from __future__ import annotations

from decimal import Decimal

from research.errors import ResearchError
from research.indicators import rsi, sma

VERSION = "example-1"

EXAMPLE_NOTE = (
    "Textbook example only. It replaces a private research rule in this "
    "showcase, it is not optimized, and it is not an investment recommendation."
)


class SmaCrossover:
    """Long when the 20-session average is above the 50-session average.

    Equality is flat. The lengths are the usual textbook pair, not a search.
    """

    strategy_id = "sma-crossover-example"
    fast = 20
    slow = 50

    def target(self, closes: list[Decimal]) -> Decimal:
        slow = sma(closes, self.slow)
        if slow["state"] != "ready":
            raise ResearchError(
                "BacktestBlocked",
                "Insufficient SMA warmup before the decision",
                {"required": self.slow, "actual": len(closes)},
            )
        fast = sma(closes, self.fast)
        fast_value = Decimal(fast["value"])
        slow_value = Decimal(slow["value"])
        return Decimal(1) if fast_value > slow_value else Decimal(0)


class RsiMidline:
    """Long when 14-session RSI is strictly above 50, otherwise flat.

    The midline is the textbook center of the oscillator, not a fitted band.
    """

    strategy_id = "rsi-midline-example"
    length = 14
    midline = Decimal(50)

    def target(self, closes: list[Decimal]) -> Decimal:
        reading = rsi(closes, self.length)
        if reading["state"] != "ready":
            raise ResearchError(
                "BacktestBlocked",
                "Insufficient RSI warmup before the decision",
                {"required": self.length + 1, "actual": len(closes)},
            )
        return Decimal(1) if Decimal(reading["value"]) > self.midline else Decimal(0)


STRATEGIES = {
    SmaCrossover.strategy_id: SmaCrossover(),
    RsiMidline.strategy_id: RsiMidline(),
}


def target(strategy_id: str, closes: list[Decimal]) -> Decimal:
    strategy = STRATEGIES.get(strategy_id)
    if strategy is None:
        raise ResearchError("StrategyRejected", "Unknown example strategy", {"strategy_id": strategy_id})
    weight = strategy.target(list(closes))
    if weight not in (Decimal(0), Decimal(1)):
        raise ResearchError("StrategyRejected", "Example strategies must return a flat or full weight")
    return weight


def ready(strategy_id: str, closes: list[Decimal]) -> bool:
    try:
        target(strategy_id, closes)
    except ResearchError as exc:
        if exc.code == "BacktestBlocked":
            return False
        raise
    return True
