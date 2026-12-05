"""Per-symbol quality gates.

A failed required gate blocks that symbol. Unknown adjustment, an uncertified
calendar, or synthetic evidence can still leave a descriptive permit, and
that permit cannot create a live observation. Missing values stay missing:
they are not coerced to zero, false, or a default adjustment.
"""

from __future__ import annotations

from research.canon import decimal_string, positive_price, require_session_date
from research.errors import ResearchError

GATE_ORDER = (
    "sample",
    "price",
    "unique_session",
    "known_time",
    "revision",
    "adjustment",
    "calendar",
    "coverage",
)


def lineage_key(symbol: str, session_date: str) -> str:
    return f"{symbol}|{session_date}|daily"


def payload_identity(bar: dict) -> dict:
    return {
        "symbol": bar["symbol"],
        "session_date": bar["session_date"],
        "open": bar["open"],
        "high": bar["high"],
        "low": bar["low"],
        "close": bar["close"],
        "volume": bar.get("volume"),
        "adjustment": bar.get("adjustment"),
        "known_at": bar.get("known_at"),
    }


def evaluate_symbol(
    symbol: str,
    bars: list[dict],
    *,
    calendar: dict | None,
    evidence_class: str,
    conflicts: set[str],
    input_root: str,
) -> dict:
    gates = []
    reasons = []

    def add(gate: str, status: str, reason: str | None, detail: dict | None = None):
        gates.append({
            "gate": gate,
            "status": status,
            "reason": reason,
            "detail": detail or {},
        })
        if status == "fail" and reason and reason not in reasons:
            reasons.append(reason)

    if not bars:
        add("sample", "fail", "NoData")
    else:
        add("sample", "pass", None, {"count": len(bars)})

    bad_prices = []
    for bar in bars:
        problem = _price_problem(bar)
        if problem:
            bad_prices.append({"session_date": bar.get("session_date"), "problem": problem})
    if bad_prices:
        add("price", "fail", "BadPrice", {"bars": bad_prices[:8], "count": len(bad_prices)})
    elif bars:
        add("price", "pass", None)
    else:
        add("price", "fail", "NoData")

    seen = {}
    duplicates = []
    for bar in bars:
        day = bar.get("session_date")
        if day in seen:
            duplicates.append(day)
        else:
            seen[day] = bar
    if duplicates:
        add("unique_session", "fail", "DuplicateSession", {"sessions": sorted(set(duplicates))})
    elif bars:
        add("unique_session", "pass", None)
    else:
        add("unique_session", "fail", "NoData")

    missing_time = [bar.get("session_date") for bar in bars if not bar.get("known_at")]
    if missing_time:
        add("known_time", "fail", "TimeUnknown", {"sessions": missing_time[:8]})
    elif bars:
        add("known_time", "pass", None)
    else:
        add("known_time", "fail", "NoData")

    if symbol in conflicts or any(lineage_key(symbol, bar["session_date"]) in conflicts for bar in bars):
        add("revision", "fail", "RevisionConflict", {"symbol": symbol})
    else:
        add("revision", "pass", None)

    adjustments = {bar.get("adjustment") for bar in bars}
    if not bars or adjustments == set() or adjustments == {None} or "unknown" in adjustments:
        add("adjustment", "fail", "AdjustmentUnknown", {"values": sorted(str(item) for item in adjustments)})
    elif len(adjustments) != 1:
        add("adjustment", "fail", "AdjustmentConflict", {"values": sorted(str(item) for item in adjustments)})
    else:
        add("adjustment", "pass", None, {"adjustment": next(iter(adjustments))})

    calendar_sessions = []
    certified = False
    if not isinstance(calendar, dict) or not calendar.get("sessions"):
        add("calendar", "fail", "CalendarUnknown")
    else:
        try:
            calendar_sessions = [require_session_date(day, "calendar.sessions") for day in calendar["sessions"]]
        except ResearchError as exc:
            add("calendar", "fail", "CalendarUnknown", {"error": exc.message})
        else:
            if len(calendar_sessions) != len(set(calendar_sessions)):
                add("calendar", "fail", "CalendarUnknown", {"error": "duplicate calendar sessions"})
            else:
                certified = calendar.get("certified") is True
                add(
                    "calendar",
                    "pass",
                    None,
                    {"certified": certified, "sessions": len(calendar_sessions)},
                )
    if certified and calendar.get("evidence_class") == "synthetic":
        # A synthetic proof cannot certify a production calendar.
        certified = False
        reasons.append("SyntheticCalendar")
        gates.append({
            "gate": "calendar_certification",
            "status": "fail",
            "reason": "SyntheticCalendar",
            "detail": {},
        })

    uncovered = []
    if calendar_sessions:
        allowed = set(calendar_sessions)
        uncovered = sorted({bar["session_date"] for bar in bars if bar.get("session_date") not in allowed})
    holes = []
    if calendar_sessions and bars and not uncovered:
        ordered = [day for day in calendar_sessions]
        present = {bar["session_date"] for bar in bars}
        first = min(bar["session_date"] for bar in bars)
        last = max(bar["session_date"] for bar in bars)
        holes = [day for day in ordered if first <= day <= last and day not in present]
    if uncovered:
        add("coverage", "fail", "CalendarUnknown", {"uncovered_sessions": uncovered[:8]})
    elif holes and certified:
        add("coverage", "fail", "MissingRequiredBar", {"sessions": holes[:8], "count": len(holes)})
    elif bars and calendar_sessions:
        add("coverage", "pass", None, {"holes": len(holes), "certified": certified})
    else:
        add("coverage", "fail", "CalendarUnknown")

    blocking = {
        "NoData",
        "BadPrice",
        "DuplicateSession",
        "TimeUnknown",
        "RevisionConflict",
        "AdjustmentUnknown",
        "AdjustmentConflict",
        "CalendarUnknown",
        "MissingRequiredBar",
    }
    blocked = any(reason in blocking for reason in reasons)
    permit = None
    if blocked:
        decision = "blocked"
    elif evidence_class == "recorded" and certified:
        decision = "live_ready"
        permit = _permit("live", symbol, input_root, bars, evidence_class, certified)
    else:
        decision = "descriptive_ready"
        permit = _permit("descriptive", symbol, input_root, bars, evidence_class, certified)
        if evidence_class != "recorded":
            if "SyntheticCannotPromote" not in reasons:
                reasons.append("SyntheticCannotPromote")
        elif not certified:
            if "CalendarUncertified" not in reasons:
                reasons.append("CalendarUncertified")

    return {
        "symbol": symbol,
        "decision": decision,
        "reasons": reasons,
        "gates": gates,
        "permit": permit,
    }


def _permit(scope, symbol, input_root, bars, evidence_class, certified):
    last = max(bar["session_date"] for bar in bars)
    return {
        "scope": scope,
        "symbol": symbol,
        "input_root": input_root,
        "through_session": last,
        "evidence_class": evidence_class,
        "calendar_certified": certified,
        "bar_count": len(bars),
    }


def _price_problem(bar: dict) -> str | None:
    try:
        prices = {name: positive_price(bar.get(name), name) for name in ("open", "high", "low", "close")}
    except ResearchError as exc:
        return exc.code if exc.code == "BadPrice" else "BadPrice"
    if prices["high"] < prices["low"]:
        return "high_below_low"
    if prices["high"] < max(prices["open"], prices["close"]):
        return "high_below_open_or_close"
    if prices["low"] > min(prices["open"], prices["close"]):
        return "low_above_open_or_close"
    volume = bar.get("volume")
    if volume is not None:
        try:
            amount = decimal_string(volume, "volume")
        except ResearchError:
            return "bad_volume"
        if amount < 0:
            return "bad_volume"
    return None
