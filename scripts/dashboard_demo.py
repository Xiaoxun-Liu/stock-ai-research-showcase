"""Build a synthetic evidence bundle, commit it, and draw the dashboards.

The prices are a deterministic formula. Nothing in this script reads a
market-data service, a broker, or an account. Re-running it with the same
arguments rewrites the same bundle and the same figures.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from math import sin
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.engine import read, run
from research.indicators import sma
from research.model import Bootstrap, EvidenceBundleRef, RequestContext, RunReport
from research.pipeline import seal_bundle

FIRST = "2022-01-03"
LAST = "2024-11-29"
SYMBOLS = {
    "SYN-A": "Synthetic Series A",
    "SYN-B": "Synthetic Series B",
    "SYN-C": "Synthetic Series C",
}


def session_days(first=FIRST, last=LAST):
    day = datetime.strptime(first, "%Y-%m-%d")
    end = datetime.strptime(last, "%Y-%m-%d")
    while day <= end:
        if day.weekday() < 5:
            yield day.date().isoformat()
        day += timedelta(days=1)


def cents(value):
    return f"{value:.2f}"


def make_series(sessions):
    series = {}
    for pos, symbol in enumerate(SYMBOLS):
        previous = 107.0 + 8 * pos
        rows = []
        for index, day in enumerate(sessions):
            closing = 107 + 8 * pos + index * 0.119 + 14 * sin(index / 48 + pos) + 6 * sin(index / 12)
            if index == len(sessions) - 2:
                closing += 12
            opening = previous + sin(index * 0.7) * 2
            high = max(opening, closing) + 0.8 + abs(sin(index)) * 2
            low = min(opening, closing) - 0.8 - abs(sin(index * 0.5)) * 2
            rows.append({
                "session_date": day,
                "open": cents(opening),
                "high": cents(high),
                "low": cents(low),
                "close": cents(closing),
                "volume": str(3_550_000 + (index * 71923 + pos * 12417) % 3_000_000),
                "known_at": f"{day}T21:00:00Z",
            })
            previous = closing
        series[symbol] = rows
    return series


def build_bundle(root, sessions=None):
    sessions = list(sessions or session_days())
    series = make_series(sessions)
    manifest = seal_bundle(
        root,
        bundle_id="synthetic-dashboard-demo",
        evidence_class="synthetic",
        calendar={
            "calendar_id": "weekday-synthetic",
            "certified": False,
            "sessions": sessions,
        },
        symbols={symbol: {"name": name} for symbol, name in SYMBOLS.items()},
        series=series,
        adjustment="none",
    )
    return manifest, series, f"{sessions[-1]}T21:00:00Z"


def commit_bundle(bundle, workspace, cutoff, request_id="synthetic-demo-1"):
    os.environ["RESEARCH_WORKSPACE"] = str(workspace)
    receipt = run(
        EvidenceBundleRef(str(bundle)),
        Bootstrap("demo", RequestContext(request_id, cutoff, "synthetic-demo")),
    )
    snapshot = read(RunReport(receipt["commit_id"]))
    return receipt, snapshot


def check_snapshot(snapshot, series):
    if snapshot["evidence_class"] != "synthetic":
        raise SystemExit("demo snapshot is not marked synthetic")
    if snapshot["live_event_count"] != 0:
        raise SystemExit("synthetic demo must not commit a live observation")
    if snapshot["market_calls"] != 0:
        raise SystemExit("demo runtime reported a market call")
    for symbol, bars in series.items():
        view = snapshot["symbols"][symbol]
        if view["decision"] != "descriptive_ready":
            raise SystemExit(f"{symbol} was not descriptive-ready: {view['decision']} {view['reasons']}")
        closes = [Decimal(bar["close"]) for bar in bars]
        if view["indicators"]["sma20"]["value"] != sma(closes, 20)["value"]:
            raise SystemExit(f"{symbol} SMA 20 does not match the committed snapshot")
        if view["indicators"]["sma50"]["value"] != sma(closes, 50)["value"]:
            raise SystemExit(f"{symbol} SMA 50 does not match the committed snapshot")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", default="examples/synthetic")
    parser.add_argument("--workspace", default="var/demo-workspace")
    parser.add_argument("--output", default="docs/images")
    args = parser.parse_args(argv)
    _manifest, series, cutoff = build_bundle(args.bundle)
    _receipt, snapshot = commit_bundle(args.bundle, args.workspace, cutoff)
    check_snapshot(snapshot, series)
    from stock_ai.dashboard import render_dashboards

    paths = render_dashboards(snapshot, series, args.output, SYMBOLS)
    print(f"Synthetic bundle: {args.bundle}")
    print(f"Commit: {snapshot['commit_id']}")
    print(f"Live observations: {snapshot['live_event_count']}")
    print(f"Daily dashboard: {paths['daily']}")
    print(f"Weekly dashboard: {paths['weekly']}")
    return paths


if __name__ == "__main__":
    main()
