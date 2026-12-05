"""Daily and weekly dashboard figures for a synthetic research snapshot.

The figures are drawings of committed output. They do not fetch prices and
they do not invent a live observation when the snapshot has none.
"""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("MPLBACKEND", "Agg")

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

PAPER = "#f6f3ec"
INK = "#1c1917"
MUTED = "#57534e"
TEAL = "#0f766e"
BLUE = "#1d4ed8"
AMBER = "#b45309"
ROSE = "#9f1239"
GRID = "#e7e5e4"
LONG = "#ccfbf1"
PANEL = "#fffdf8"


def render_dashboards(snapshot, series, output_dir, names):
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    daily = output / "daily_dashboard.png"
    weekly = output / "weekly_dashboard.png"
    _daily(snapshot, series, names, daily)
    _weekly(snapshot, series, names, weekly)
    return {"daily": str(daily), "weekly": str(weekly)}


def _daily(snapshot, series, names, path):
    fig = plt.figure(figsize=(14.6, 9.5), dpi=140, facecolor=PAPER)
    grid = fig.add_gridspec(
        3, 3,
        height_ratios=[1.45, 1.0, 0.92],
        width_ratios=[1.25, 1.15, 0.95],
        left=0.055, right=0.985, top=0.76, bottom=0.07,
        hspace=0.48, wspace=0.32,
    )
    symbols = list(series)
    primary = symbols[0]
    price = fig.add_subplot(grid[0, :2])
    rsi_ax = fig.add_subplot(grid[0, 2])
    _header(fig, "Daily research dashboard", snapshot, primary)
    _price_panel(price, series[primary], _book(snapshot, primary, "sma-crossover-example"), names[primary], primary)
    _rsi_panel(rsi_ax, series[primary])
    for axis, symbol in zip((fig.add_subplot(grid[1, 0]), fig.add_subplot(grid[1, 1])), symbols[1:3]):
        _mini_price(axis, series[symbol], names[symbol], symbol)
    _stats(fig.add_subplot(grid[1, 2]), snapshot, primary, names[primary])
    _equity(fig.add_subplot(grid[2, :2]), snapshot, series[primary], primary)
    _gates(fig.add_subplot(grid[2, 2]), snapshot, names)
    fig.savefig(path, dpi=140, facecolor=fig.get_facecolor())
    plt.close(fig)


def _weekly(snapshot, series, names, path):
    fig = plt.figure(figsize=(14.6, 9.5), dpi=140, facecolor=PAPER)
    grid = fig.add_gridspec(
        2, 3,
        height_ratios=[1.35, 0.72],
        left=0.055, right=0.985, top=0.76, bottom=0.08,
        hspace=0.42, wspace=0.28,
    )
    primary = next(iter(series))
    _header(fig, "Weekly research dashboard", snapshot, primary, weekly=True)
    for index, symbol in enumerate(series):
        _weekly_panel(fig.add_subplot(grid[0, index]), series[symbol], snapshot, names[symbol], symbol)
    _weekly_note(fig.add_subplot(grid[1, :]), snapshot, series, names)
    fig.savefig(path, dpi=140, facecolor=fig.get_facecolor())
    plt.close(fig)


def _header(fig, title, snapshot, primary, weekly=False):
    fig.text(
        0.055, 0.965, " SYNTHETIC DEMO ",
        color="white", fontsize=9, fontweight="bold", va="center",
        bbox=dict(boxstyle="round,pad=0.28", facecolor=TEAL, edgecolor="none"),
    )
    fig.text(0.055, 0.915, title, color=INK, fontsize=20, fontweight="bold", va="center")
    live = snapshot["live_event_count"]
    kind = "Weekly bars are derived from the daily series." if weekly else "One committed daily snapshot."
    fig.text(
        0.055, 0.868,
        f"{kind} Evidence: {snapshot['evidence_class']}. "
        f"Live observations: {live}. Example SMA crossover and RSI, not a production rule.",
        color=MUTED, fontsize=10, va="center",
    )


def _price_panel(axis, bars, book, name, symbol):
    dates = [_date(bar["session_date"]) for bar in bars]
    closes = [_number(bar["close"]) for bar in bars]
    fast = _sma(closes, 20)
    slow = _sma(closes, 50)
    _shade_long(axis, dates, book)
    axis.plot(dates, closes, color=INK, linewidth=1.15, label="Close")
    axis.plot(dates, fast, color=AMBER, linewidth=1.2, label="SMA 20")
    axis.plot(dates, slow, color=BLUE, linewidth=1.2, label="SMA 50")
    _polish(axis, dates[0], dates[-1], interval=4)
    axis.set_title(f"{symbol}  ·  {name}", loc="left", color=INK, fontsize=12, pad=6)
    axis.legend(frameon=False, ncol=3, fontsize=8, loc="upper left")
    axis.set_ylabel("Price")


def _mini_price(axis, bars, name, symbol):
    dates = [_date(bar["session_date"]) for bar in bars]
    closes = [_number(bar["close"]) for bar in bars]
    axis.plot(dates, closes, color=INK, linewidth=1.0)
    axis.plot(dates, _sma(closes, 50), color=BLUE, linewidth=1.0)
    _polish(axis, dates[0], dates[-1], interval=8)
    axis.set_title(f"{symbol}  ·  {name}", loc="left", color=INK, fontsize=11, pad=6)
    axis.tick_params(labelsize=7)


def _rsi_panel(axis, bars):
    dates = [_date(bar["session_date"]) for bar in bars]
    values = _rsi(bars)
    axis.plot(dates, values, color=TEAL, linewidth=1.15)
    axis.axhline(50, color=AMBER, linewidth=0.9, linestyle="--")
    axis.axhline(30, color=GRID, linewidth=0.8)
    axis.axhline(70, color=GRID, linewidth=0.8)
    axis.set_ylim(0, 100)
    _polish(axis, dates[0], dates[-1], interval=8)
    axis.set_title("RSI 14  ·  example uses 50", loc="left", color=INK, fontsize=11, pad=6)
    axis.set_ylabel("RSI")


def _stats(axis, snapshot, symbol, name):
    axis.set_axis_off()
    axis.set_facecolor(PANEL)
    view = snapshot["symbols"][symbol]
    book = _book(snapshot, symbol, "sma-crossover-example")
    rsi_now = (view.get("indicators") or {}).get("rsi14") or {}
    weight = (view.get("example_weights") or {}).get("sma-crossover-example")
    lines = [
        name,
        f"Decision  {view['decision'].replace('_', ' ')}",
        f"Bars  {view['bar_count']}",
        f"Example SMA weight  {'warmup' if weight is None else weight}",
        f"RSI 14  {_ready(rsi_now)}",
        f"Simulated equity  {_money(book['final_equity']) if book else 'none'}",
        f"Simulated events  {len(book['events']) if book else 0}",
        f"Live observations  {snapshot['live_event_count']}",
        "Cutoff",
        snapshot["cutoff"],
    ]
    axis.set_xlim(0, 1)
    axis.set_ylim(0, 1)
    axis.text(0.04, 0.96, "Snapshot", color=TEAL, fontsize=11, fontweight="bold", va="top")
    axis.text(0.04, 0.84, "\n".join(lines), color=INK, fontsize=9, va="top", family="DejaVu Sans", linespacing=1.45)


def _equity(axis, snapshot, bars, symbol):
    book = _book(snapshot, symbol, "sma-crossover-example")
    if not book:
        axis.set_axis_off()
        axis.text(0.0, 0.5, "No simulated book for a blocked symbol.", color=MUTED)
        return
    dates = [_date(point["session_date"]) for point in book["curve"]]
    equity = [_number(point["equity"]) for point in book["curve"]]
    initial = _number(book["curve"][0]["equity"])
    invested = _invested(bars, initial)
    axis.plot(dates, equity, color=TEAL, linewidth=1.35, label="SMA example book")
    axis.plot(dates, invested, color=MUTED, linewidth=1.0, linestyle="--", label="Fully invested at first close")
    _polish(axis, dates[0], dates[-1], interval=4)
    axis.yaxis.set_major_formatter(plt.FuncFormatter(lambda value, _pos: f"{value:,.0f}"))
    axis.set_title(f"{symbol} simulated book  ·  not an account and not an order", loc="left", color=INK, fontsize=11, pad=6)
    axis.set_ylabel("Equity")
    axis.legend(frameon=False, fontsize=8, loc="upper left")


def _gates(axis, snapshot, names):
    axis.set_axis_off()
    axis.set_xlim(0, 1)
    axis.set_ylim(0, 1)
    axis.text(0.0, 0.96, "Quality gates", color=TEAL, fontsize=11, fontweight="bold", va="top")
    y = 0.78
    for symbol, view in snapshot["symbols"].items():
        color = TEAL if view["decision"] != "blocked" else ROSE
        axis.text(0.0, y, symbol, color=INK, fontsize=10, fontweight="bold", va="top")
        axis.text(0.34, y, view["decision"].replace("_", " "), color=color, fontsize=10, va="top")
        y -= 0.12
        axis.text(0.0, y, _gate_note(view), color=MUTED, fontsize=8, va="top")
        y -= 0.16


def _weekly_panel(axis, bars, snapshot, name, symbol):
    weeks = _weeks(bars)
    book = _book(snapshot, symbol, "sma-crossover-example")
    weight_by_day = {}
    if book:
        weight_by_day = {point["session_date"]: point["weight"] for point in book["curve"]}
    for index, week in enumerate(weeks):
        color = TEAL if week["close"] >= week["open"] else ROSE
        axis.plot([index, index], [week["low"], week["high"]], color=color, linewidth=0.8)
        bottom = min(week["open"], week["close"])
        height = abs(week["close"] - week["open"]) or Decimal("0.01")
        axis.add_patch(Rectangle((index - 0.28, float(bottom)), 0.56, float(height), facecolor=color, edgecolor=color))
        if weight_by_day.get(week["label"]) == "1":
            span = float(week["high"] - week["low"]) or 1.0
            axis.plot(index, float(week["low"]) - span * 0.08, marker="o", color=BLUE, markersize=3.5)
    closes = [week["close"] for week in weeks]
    average = _sma(closes, 10)
    axis.plot(range(len(weeks)), average, color=AMBER, linewidth=1.15)
    _polish(axis)
    axis.set_xlim(-0.8, max(len(weeks) - 0.2, 1))
    axis.margins(y=0.12)
    axis.set_title(f"{symbol}  ·  {name}", loc="left", color=INK, fontsize=11, pad=6)
    _week_ticks(axis, weeks)


def _weekly_note(axis, snapshot, series, names):
    axis.set_axis_off()
    axis.set_xlim(0, 1)
    axis.set_ylim(0, 1)
    primary = next(iter(series))
    book = _book(snapshot, primary, "sma-crossover-example")
    last_weight = "warmup"
    if book and book["curve"]:
        last = book["curve"][-1]["weight"]
        last_weight = "warmup" if last is None else last
    names_line = ", ".join(f"{symbol} ({names[symbol]})" for symbol in series)
    axis.text(0.0, 0.96, "How to read the weekly figure", color=TEAL, fontsize=12, fontweight="bold", va="top")
    axis.text(
        0.0, 0.78,
        "Each candle is one ISO week of weekday sessions from the synthetic daily series.\n"
        "A week with fewer than five sessions is left out rather than padded.\n"
        "The amber line is a 10-week average drawn for display. It is not a second research rule.\n"
        "Blue dots mark weeks whose last daily session had an example SMA weight of 1.\n"
        f"Committed live observations remain {snapshot['live_event_count']}. "
        f"Last daily SMA weight for {primary}: {last_weight}.\n"
        f"Symbols: {names_line}. The demo calendar is an uncertified weekday list.",
        color=INK, fontsize=10, va="top", linespacing=1.45,
    )


def _book(snapshot, symbol, strategy_id):
    for book in snapshot["ledger"]["books"]:
        if book["symbol"] == symbol and book["spec"]["strategy_id"] == strategy_id:
            return book
    return None


def _shade_long(axis, dates, book):
    if not book:
        return
    spans = []
    start = None
    for point in book["curve"]:
        if point["weight"] == "1" and start is None:
            start = point["session_date"]
        if point["weight"] != "1" and start is not None:
            spans.append((start, point["session_date"]))
            start = None
    if start is not None:
        spans.append((start, book["curve"][-1]["session_date"]))
    for left, right in spans:
        axis.axvspan(_date(left), _date(right), color=LONG, alpha=0.7, linewidth=0)


def _invested(bars, initial):
    first = _number(bars[0]["close"])
    shares = initial / first
    return [shares * _number(bar["close"]) for bar in bars]


def _weeks(bars):
    groups = {}
    for bar in bars:
        year, week, _weekday = _date(bar["session_date"]).isocalendar()
        groups.setdefault((year, week), []).append(bar)
    weeks = []
    for key in sorted(groups):
        rows = sorted(groups[key], key=lambda bar: bar["session_date"])
        if len(rows) < 5:
            continue
        weeks.append({
            "label": rows[-1]["session_date"],
            "open": _number(rows[0]["open"]),
            "high": max(_number(row["high"]) for row in rows),
            "low": min(_number(row["low"]) for row in rows),
            "close": _number(rows[-1]["close"]),
        })
    return weeks


def _sma(values, length):
    out = [None] * len(values)
    running = Decimal(0)
    for index, value in enumerate(values):
        number = value if isinstance(value, Decimal) else Decimal(value)
        running += number
        if index >= length:
            previous = values[index - length]
            running -= previous if isinstance(previous, Decimal) else Decimal(previous)
        if index >= length - 1:
            out[index] = running / Decimal(length)
    return [float("nan") if value is None else float(value) for value in out]


def _rsi(bars, length=14):
    closes = [_number(bar["close"]) for bar in bars]
    out = [float("nan")] * len(closes)
    if len(closes) <= length:
        return out
    gains = []
    losses = []
    for previous, close in zip(closes, closes[1:]):
        change = close - previous
        gains.append(change if change > 0 else Decimal(0))
        losses.append(-change if change < 0 else Decimal(0))
    avg_gain = sum(gains[:length], Decimal(0)) / Decimal(length)
    avg_loss = sum(losses[:length], Decimal(0)) / Decimal(length)
    out[length] = float(_rsi_value(avg_gain, avg_loss))
    for offset, (gain, loss) in enumerate(zip(gains[length:], losses[length:]), start=length + 1):
        avg_gain = (avg_gain * Decimal(length - 1) + gain) / Decimal(length)
        avg_loss = (avg_loss * Decimal(length - 1) + loss) / Decimal(length)
        out[offset] = float(_rsi_value(avg_gain, avg_loss))
    return out


def _rsi_value(avg_gain, avg_loss):
    if avg_gain == 0 and avg_loss == 0:
        return Decimal(50)
    if avg_loss == 0:
        return Decimal(100)
    if avg_gain == 0:
        return Decimal(0)
    relative = avg_gain / avg_loss
    return Decimal(100) - (Decimal(100) / (Decimal(1) + relative))


def _gate_note(view):
    failed = [gate["reason"] for gate in view["gates"] if gate["status"] == "fail" and gate["reason"]]
    if failed:
        return ", ".join(failed)
    phrases = {
        "SyntheticCannotPromote": "synthetic evidence, not a live observation",
        "CalendarUncertified": "calendar is uncertified",
        "OriginIsolated": "origin cannot promote",
    }
    notes = [phrases.get(reason, reason) for reason in view["reasons"]]
    return notes[0] if notes else "required gates passed"


def _polish(axis, start=None, end=None, *, interval=4):
    axis.set_facecolor(PANEL)
    axis.grid(True, color=GRID, linewidth=0.6)
    axis.spines["top"].set_visible(False)
    axis.spines["right"].set_visible(False)
    axis.spines["left"].set_color("#d6d3d1")
    axis.spines["bottom"].set_color("#d6d3d1")
    axis.tick_params(colors=MUTED, labelsize=8)
    if start is not None and end is not None:
        axis.set_xlim(start, end)
        axis.xaxis.set_major_locator(mdates.MonthLocator(interval=interval))
        axis.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))


def _week_ticks(axis, weeks):
    if not weeks:
        return
    step = max(1, len(weeks) // 6)
    ticks = list(range(0, len(weeks), step))
    axis.set_xticks(ticks)
    axis.set_xticklabels([weeks[index]["label"][:7] for index in ticks], fontsize=7)


def _ready(item):
    if not item or item.get("state") != "ready":
        return "warmup"
    return f"{Decimal(item['value']):.1f}"


def _money(value):
    if value is None:
        return "none"
    return f"{Decimal(value):,.2f}"


def _date(value):
    from datetime import datetime
    return datetime.strptime(value, "%Y-%m-%d")


def _number(value):
    return Decimal(value)
