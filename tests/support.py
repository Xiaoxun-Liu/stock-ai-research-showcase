"""Small synthetic bundles for the runtime tests."""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal

from research.model import Bootstrap, EvidenceBundleRef, LiveTick, Replay, RequestContext
from research.pipeline import seal_bundle


def stamp(day: str) -> str:
    return f"{day}T21:00:00Z"


def business_days(start: str, count: int) -> list[str]:
    day = datetime.strptime(start, "%Y-%m-%d")
    found = []
    while len(found) < count:
        if day.weekday() < 5:
            found.append(day.date().isoformat())
        day += timedelta(days=1)
    return found


def bar(day: str, close, *, open_=None, high=None, low=None, volume="1000", known_at=None) -> dict:
    close_n = Decimal(str(close))
    open_n = close_n if open_ is None else Decimal(str(open_))
    high_n = max(open_n, close_n) + Decimal("1") if high is None else Decimal(str(high))
    low_n = min(open_n, close_n) - Decimal("1") if low is None else Decimal(str(low))
    return {
        "session_date": day,
        "open": format(open_n, "f"),
        "high": format(high_n, "f"),
        "low": format(low_n, "f"),
        "close": format(close_n, "f"),
        "volume": volume,
        "known_at": stamp(day) if known_at is None else known_at,
    }


def make_bundle(
    root,
    days,
    closes_by_symbol,
    *,
    evidence_class="synthetic",
    certified=False,
    adjustment="none",
    calendar_sessions=None,
    symbols=None,
):
    series = {}
    for symbol, closes in closes_by_symbol.items():
        series[symbol] = [bar(day, close) for day, close in zip(days, closes)]
    names = symbols or {symbol: {"name": f"Series {symbol}"} for symbol in closes_by_symbol}
    calendar = {
        "calendar_id": "test-calendar",
        "certified": certified,
        "sessions": list(days if calendar_sessions is None else calendar_sessions),
    }
    return seal_bundle(
        root,
        bundle_id="unit",
        evidence_class=evidence_class,
        calendar=calendar,
        symbols=names,
        series=series,
        adjustment=adjustment,
    )


@contextmanager
def bind(path):
    previous = os.environ.get("RESEARCH_WORKSPACE")
    os.environ["RESEARCH_WORKSPACE"] = str(path)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("RESEARCH_WORKSPACE", None)
        else:
            os.environ["RESEARCH_WORKSPACE"] = previous


def execute(bundle, workspace, cutoff, *, intent="bootstrap", request_id="request-1", namespace="demo"):
    from research.engine import run

    kinds = {"bootstrap": Bootstrap, "replay": Replay, "live": LiveTick}
    with bind(workspace):
        return run(
            EvidenceBundleRef(str(bundle)),
            kinds[intent](namespace, RequestContext(request_id, cutoff, "test-session")),
        )
