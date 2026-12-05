"""Causal indicators over a prefix of completed sessions.

Each function sees only the closes it is given. A short prefix returns an
insufficient state instead of a seeded guess. Values are decimal strings.
"""

from __future__ import annotations

from decimal import Decimal

from research.canon import text_decimal


def sma(closes: list[Decimal], length: int) -> dict:
    if length <= 0:
        raise ValueError("SMA length must be positive")
    if len(closes) < length:
        return {"state": "insufficient_sample", "required": length, "actual": len(closes)}
    value = sum(closes[-length:], Decimal(0)) / Decimal(length)
    return {
        "state": "ready",
        "value": text_decimal(value),
        "required": length,
        "actual": len(closes),
    }


def sma_series(closes: list[Decimal], length: int) -> list[Decimal | None]:
    out: list[Decimal | None] = [None] * len(closes)
    if length <= 0:
        return out
    running = Decimal(0)
    for index, close in enumerate(closes):
        running += close
        if index >= length:
            running -= closes[index - length]
        if index >= length - 1:
            out[index] = running / Decimal(length)
    return out


def ema(closes: list[Decimal], length: int) -> dict:
    """SMA seed over the first `length` closes, then alpha = 2 / (length + 1).

    A series that is exactly `length` long is seed-only. That is warmup, not
    evidence that the average has converged.
    """

    if length <= 0:
        raise ValueError("EMA length must be positive")
    if len(closes) < length:
        return {"state": "insufficient_sample", "required": length, "actual": len(closes)}
    alpha = Decimal(2) / Decimal(length + 1)
    value = sum(closes[:length], Decimal(0)) / Decimal(length)
    for close in closes[length:]:
        value = alpha * close + (Decimal(1) - alpha) * value
    return {
        "state": "ready",
        "value": text_decimal(value),
        "required": length,
        "actual": len(closes),
        "seed_only": len(closes) == length,
    }


def rsi(closes: list[Decimal], length: int = 14) -> dict:
    """Wilder RSI. Flat differences are 50, only gains are 100, only losses are 0."""

    if length <= 0:
        raise ValueError("RSI length must be positive")
    required = length + 1
    if len(closes) < required:
        return {"state": "insufficient_sample", "required": required, "actual": len(closes)}
    gains = []
    losses = []
    for previous, close in zip(closes, closes[1:]):
        change = close - previous
        gains.append(change if change > 0 else Decimal(0))
        losses.append(-change if change < 0 else Decimal(0))
    avg_gain = sum(gains[:length], Decimal(0)) / Decimal(length)
    avg_loss = sum(losses[:length], Decimal(0)) / Decimal(length)
    for gain, loss in zip(gains[length:], losses[length:]):
        avg_gain = (avg_gain * Decimal(length - 1) + gain) / Decimal(length)
        avg_loss = (avg_loss * Decimal(length - 1) + loss) / Decimal(length)
    if avg_gain == 0 and avg_loss == 0:
        value = Decimal(50)
    elif avg_loss == 0:
        value = Decimal(100)
    elif avg_gain == 0:
        value = Decimal(0)
    else:
        relative = avg_gain / avg_loss
        value = Decimal(100) - (Decimal(100) / (Decimal(1) + relative))
    return {
        "state": "ready",
        "value": text_decimal(value),
        "required": required,
        "actual": len(closes),
    }


def rsi_series(closes: list[Decimal], length: int = 14) -> list[Decimal | None]:
    out: list[Decimal | None] = [None] * len(closes)
    for index in range(length, len(closes)):
        item = rsi(closes[: index + 1], length)
        if item["state"] == "ready":
            out[index] = Decimal(item["value"])
    return out


def describe(closes: list[Decimal]) -> dict:
    return {
        "sma20": sma(closes, 20),
        "sma50": sma(closes, 50),
        "ema20": ema(closes, 20),
        "rsi14": rsi(closes, 14),
    }
