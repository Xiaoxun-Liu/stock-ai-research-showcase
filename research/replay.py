"""As-of selection and horizon checks that refuse to look past a cutoff.

The discovery session is not counted. A missing target session stays null.
The next available session is not a substitute, and an uncertified calendar
does not produce a measured price change.
"""

from __future__ import annotations

from decimal import Decimal

from research.canon import cutoff_session, parse_explicit_utc, text_decimal

HORIZONS = (5, 10, 20)


def select_visible(bars: list[dict], cutoff: str) -> tuple[list[dict], int]:
    """Keep bars whose known time is at or before the frozen cutoff."""

    limit = parse_explicit_utc(cutoff)
    limit_day = cutoff_session(cutoff)
    visible = []
    excluded = 0
    for bar in bars:
        session = bar.get("session_date")
        known = bar.get("known_at")
        if not session:
            excluded += 1
            continue
        future_session = session > limit_day
        future_known = bool(known) and parse_explicit_utc(known) > limit
        if future_session or future_known:
            excluded += 1
            continue
        visible.append(bar)
    visible.sort(key=lambda bar: (bar["session_date"], bar.get("symbol", "")))
    return visible, excluded


def evaluate_horizons(
    discovery_session: str,
    first_price: Decimal,
    bars_by_session: dict[str, dict],
    calendar: dict | None,
) -> list[dict]:
    certified = isinstance(calendar, dict) and calendar.get("certified") is True
    sessions = list(calendar.get("sessions") or []) if isinstance(calendar, dict) else []
    if certified and calendar.get("evidence_class") == "synthetic":
        certified = False
    rows = []
    for horizon in HORIZONS:
        if not certified:
            rows.append({
                "horizon": horizon,
                "target_session": None,
                "value": None,
                "reason": "CalendarUncertified",
            })
            continue
        if discovery_session not in sessions:
            rows.append({
                "horizon": horizon,
                "target_session": None,
                "value": None,
                "reason": "CalendarUnknown",
            })
            continue
        anchor = sessions.index(discovery_session)
        target_index = anchor + horizon
        if target_index >= len(sessions):
            rows.append({
                "horizon": horizon,
                "target_session": None,
                "value": None,
                "reason": "NotMature",
            })
            continue
        target = sessions[target_index]
        bar = bars_by_session.get(target)
        if bar is None:
            rows.append({
                "horizon": horizon,
                "target_session": target,
                "value": None,
                "reason": "MissingTargetDay",
            })
            continue
        endpoint = Decimal(bar["close"])
        change = endpoint / first_price - Decimal(1)
        rows.append({
            "horizon": horizon,
            "target_session": target,
            "value": text_decimal(change),
            "reason": "Measured",
        })
    return rows


def observation_visible(observation: dict, as_known_at: str) -> bool:
    known = observation.get("known_at")
    if not known:
        return False
    return parse_explicit_utc(known) <= parse_explicit_utc(as_known_at)
