"""research.run and research.read.

One call commits quality decisions, example-strategy state, and simulated
books from a single evidence root. Read reconstructs a committed snapshot
and does not fetch market data or rewrite the snapshot.
"""

from __future__ import annotations

import csv
import io
import json
import os
from decimal import Decimal

from research.canon import digest_obj, text_decimal
from research.errors import ResearchError
from research.indicators import describe
from research.ledger import simulate_book
from research.model import (
    Bootstrap,
    EvidenceBundleRef,
    ExportReport,
    LiveTick,
    Replay,
    RunReport,
    SignalReport,
    SymbolReport,
)
from research.pipeline import index_bars, load_bundle, parse_bars
from research.quality import evaluate_symbol
from research.replay import evaluate_horizons, observation_visible, select_visible
from research.store import (
    WriterLock,
    commit_count,
    fetch_commit,
    fetch_commit_by_command,
    init_schema,
    insert_commit,
    load_lineage,
    log_rejection,
    next_seq,
    open_reader,
    open_writer,
    parent_commit_id,
    write_blobs,
)
from research.strategy import EXAMPLE_NOTE, STRATEGIES, target
from research.version import CODE_VERSION, EXAMPLE_STRATEGIES, POLICY_VERSION

PRIMARY_BOOKS = (
    ("book-sma-example", "sma-crossover-example"),
    ("book-rsi-example", "rsi-midline-example"),
)


def run(bundle, intent):
    workspace = _workspace()
    root = bundle.root if isinstance(bundle, EvidenceBundleRef) else str(bundle)
    name, namespace, context = _intent(intent)
    lock = WriterLock(workspace)
    lock.acquire()
    conn = None
    try:
        try:
            loaded = load_bundle(root)
            parsed = index_bars(parse_bars(loaded))
        except ResearchError as exc:
            log_rejection(workspace, exc)
            raise
        command_id = digest_obj({
            "code_version": CODE_VERSION,
            "cutoff": context.frozen_decision_cutoff,
            "decision_session": context.decision_session,
            "input_root": loaded["input_root"],
            "intent": name,
            "namespace": namespace,
            "policy_version": POLICY_VERSION,
            "request_id": context.request_id,
            "strategies": list(EXAMPLE_STRATEGIES),
        })
        conn = open_writer(workspace)
        init_schema(conn)
        existing = fetch_commit_by_command(conn, command_id)
        if existing is not None:
            return _receipt(json.loads(existing["payload_json"]), replayed=True)
        write_blobs(workspace, loaded["artifacts"])
        visible, excluded = select_visible(parsed, context.frozen_decision_cutoff)
        conflicts = _conflicts(load_lineage(conn), visible)
        symbols = _symbol_names(loaded, visible)
        grouped = {symbol: [] for symbol in symbols}
        for bar in visible:
            grouped.setdefault(bar["symbol"], []).append(bar)
            symbols.add(bar["symbol"])
        symbol_names = sorted(symbols)
        calendar = _calendar_for(loaded)
        reports = []
        for symbol in symbol_names:
            reports.append(evaluate_symbol(
                symbol,
                grouped.get(symbol, []),
                calendar=calendar,
                evidence_class=loaded["evidence_class"],
                conflicts=conflicts,
                input_root=loaded["input_root"],
            ))
        allow_live = isinstance(intent, LiveTick)
        symbol_views = {}
        observations = []
        gate_rows = []
        for report, symbol in zip(reports, symbol_names):
            view, found = _symbol_view(
                report,
                grouped.get(symbol, []),
                calendar=calendar,
                evidence_class=loaded["evidence_class"],
                allow_live=allow_live,
                intent_name=name,
            )
            symbol_views[symbol] = view
            observations.extend(found)
            for gate in report["gates"]:
                gate_rows.append({"symbol": symbol, **gate})
        books = []
        for symbol, view in symbol_views.items():
            if view["decision"] == "blocked":
                continue
            owned = grouped.get(symbol, [])
            view["books"] = []
            for book_id, strategy_id in PRIMARY_BOOKS:
                book = simulate_book(f"{book_id}-{symbol}", owned, strategy_id)
                view["books"].append({
                    "book_id": book["spec"]["book_id"],
                    "strategy_id": strategy_id,
                    "final_equity": book["final_equity"],
                    "balances": book["balances"],
                    "event_count": len(book["events"]),
                    "curve_last": book["curve"][-1] if book["curve"] else None,
                })
                books.append({
                    "symbol": symbol,
                    "spec": book["spec"],
                    "note": book["note"],
                    "events": book["events"],
                    "balances": book["balances"],
                    "curve": book["curve"],
                    "final_equity": book["final_equity"],
                })
        live_events = [item for item in observations if item["mode"] == "live"]
        seq = next_seq(conn)
        parent = parent_commit_id(conn)
        body = {
            "code_version": CODE_VERSION,
            "policy_version": POLICY_VERSION,
            "intent": name,
            "namespace": namespace,
            "request_id": context.request_id,
            "cutoff": context.frozen_decision_cutoff,
            "decision_session": context.decision_session,
            "input_root": loaded["input_root"],
            "evidence_class": loaded["evidence_class"],
            "parent_commit_id": parent,
            "seq": seq,
            "excluded_future_bars": excluded,
            "market_calls": 0,
            "market_call_success_rate": "not_applicable",
            "symbols": symbol_views,
            "observations": observations,
            "ledger": {
                "mode": "SIMULATED",
                "note": EXAMPLE_NOTE,
                "books": books,
            },
            "live_event_count": len(live_events),
            "paused_symbols": [
                symbol for symbol, view in symbol_views.items() if view["decision"] == "blocked"
            ],
        }
        body["command_id"] = command_id
        body["commit_id"] = digest_obj({"body": body, "command_id": command_id})
        body["commit_acknowledged_at"] = "unknown"
        insert_commit(conn, body, visible, gate_rows)
        return _receipt(body, replayed=False)
    finally:
        if conn is not None:
            conn.close()
        lock.release()


def read(query):
    workspace = _workspace()
    conn = open_reader(workspace)
    try:
        if isinstance(query, (RunReport, SymbolReport, ExportReport)):
            row = fetch_commit(conn, query.commit_id)
            payload = json.loads(row["payload_json"])
            if isinstance(query, RunReport):
                return payload
            if isinstance(query, SymbolReport):
                view = payload["symbols"].get(query.symbol)
                if view is None:
                    raise ResearchError("NoData", "symbol is not in this commit", {"symbol": query.symbol})
                return {"commit_id": payload["commit_id"], "symbol": query.symbol, **view}
            return _export(payload, query.format)
        if isinstance(query, SignalReport):
            return _signal(conn, query)
        raise ResearchError("Rejected", "unsupported read query")
    finally:
        conn.close()


def workspace_commit_count(workspace=None) -> int:
    conn = open_reader(workspace or _workspace())
    try:
        return commit_count(conn)
    finally:
        conn.close()


def _symbol_view(report, bars, *, calendar, evidence_class, allow_live, intent_name):
    ordered = sorted(bars, key=lambda bar: bar["session_date"])
    closes = [Decimal(bar["close"]) for bar in ordered]
    features = describe(closes) if report["decision"] != "blocked" and closes else None
    weights = {}
    if features is not None:
        for strategy_id in STRATEGIES:
            try:
                weights[strategy_id] = text_decimal(target(strategy_id, closes))
            except ResearchError as exc:
                if exc.code != "BacktestBlocked":
                    raise
                weights[strategy_id] = None
    live_scope = allow_live and report["decision"] == "live_ready"
    observations = []
    if report["decision"] != "blocked":
        observations = _observations(
            ordered,
            calendar=calendar,
            evidence_class=evidence_class,
            live_scope=live_scope,
        )
    view = {
        "symbol": report["symbol"],
        "decision": report["decision"],
        "reasons": list(report["reasons"]),
        "gates": report["gates"],
        "permit": report["permit"],
        "indicators": features,
        "example_weights": weights,
        "example_note": EXAMPLE_NOTE,
        "bar_count": len(ordered),
        "last_session": ordered[-1]["session_date"] if ordered else None,
        "live_suppressed": None if live_scope or report["decision"] == "blocked" else intent_name,
        "observations": observations,
    }
    return view, observations


def _observations(bars, *, calendar, evidence_class, live_scope):
    found = []
    previous = {strategy_id: None for strategy_id in STRATEGIES}
    closes = []
    calendar_view = dict(calendar or {})
    calendar_view["evidence_class"] = evidence_class
    by_session = {item["session_date"]: item for item in bars}
    for index, bar in enumerate(bars):
        if index > 0:
            prefix = list(closes)
            anchor = bars[index - 1]
            for strategy_id in STRATEGIES:
                try:
                    weight = target(strategy_id, prefix)
                except ResearchError as exc:
                    if exc.code != "BacktestBlocked":
                        raise
                    continue
                prior = previous[strategy_id]
                previous[strategy_id] = weight
                if prior == weight or (prior is None and weight == Decimal(0)):
                    continue
                kind = "example-enter" if weight == Decimal(1) else "example-exit"
                first_price = Decimal(anchor["close"])
                horizons = evaluate_horizons(
                    anchor["session_date"], first_price, by_session, calendar_view
                )
                identity = {
                    "kind": kind,
                    "session_date": anchor["session_date"],
                    "strategy_id": strategy_id,
                    "symbol": anchor["symbol"],
                    "weight": text_decimal(weight),
                }
                found.append({
                    **identity,
                    "observation_id": digest_obj(identity),
                    "first_price": text_decimal(first_price),
                    "price_kind": "decision_session_close",
                    "known_at": anchor["known_at"],
                    "mode": "live" if live_scope else "simulated",
                    "note": EXAMPLE_NOTE,
                    "horizons": horizons,
                })
        closes.append(Decimal(bar["close"]))
    return found


def _conflicts(prior: dict[str, set[str]], bars: list[dict]) -> set[str]:
    conflicted = set()
    for bar in bars:
        previous = prior.get(bar["lineage_key"], set())
        if previous and bar["payload_hash"] not in previous:
            conflicted.add(bar["lineage_key"])
        if len(previous | {bar["payload_hash"]}) > 1:
            conflicted.add(bar["lineage_key"])
    return conflicted


def _symbol_names(loaded, bars):
    names = set(loaded["symbols"])
    names.update(bar["symbol"] for bar in bars)
    return names


def _calendar_for(loaded):
    calendar = loaded["calendar"]
    if not isinstance(calendar, dict):
        return None
    view = dict(calendar)
    view["evidence_class"] = loaded["evidence_class"]
    return view


def _intent(intent):
    if isinstance(intent, Bootstrap):
        return "bootstrap", intent.namespace, intent.context
    if isinstance(intent, Replay):
        return "replay", intent.namespace, intent.context
    if isinstance(intent, LiveTick):
        return "live", intent.namespace, intent.context
    raise ResearchError("Rejected", "unsupported run intent")


def _receipt(payload, *, replayed: bool):
    return {
        "status": "committed",
        "replayed_command": replayed,
        "command_id": payload["command_id"],
        "commit_id": payload["commit_id"],
        "commit_seq": payload["seq"],
        "commit_acknowledged_at": payload.get("commit_acknowledged_at", "unknown"),
        "intent": payload["intent"],
        "input_root": payload["input_root"],
        "live_event_count": payload["live_event_count"],
        "paused_symbols": payload["paused_symbols"],
        "market_calls": payload["market_calls"],
        "market_call_success_rate": payload["market_call_success_rate"],
        "evidence_class": payload["evidence_class"],
    }


def _export(payload, fmt):
    if fmt == "json":
        return payload
    if fmt == "markdown":
        return {"format": "markdown", "body": _markdown(payload)}
    if fmt == "csv":
        return {"format": "csv", "body": _csv(payload)}
    raise ResearchError("Rejected", "unsupported export format")


def _markdown(payload) -> str:
    lines = [
        "# Research snapshot",
        "",
        f"- Commit: `{payload['commit_id']}`",
        f"- Intent: {payload['intent']}",
        f"- Evidence class: {payload['evidence_class']}",
        f"- Cutoff: {payload['cutoff']}",
        f"- Live observations: {payload['live_event_count']}",
        f"- Market calls: {payload['market_calls']} (success rate {payload['market_call_success_rate']})",
        "",
        "Example strategy state is a textbook stand-in, not a production research rule.",
        "",
    ]
    for symbol, view in payload["symbols"].items():
        lines.append(f"## {symbol}")
        lines.append("")
        lines.append(f"- Decision: {view['decision']}")
        if view["reasons"]:
            lines.append(f"- Notes: {', '.join(view['reasons'])}")
        lines.append(f"- Bars: {view['bar_count']}")
        weights = view.get("example_weights") or {}
        for strategy_id, weight in weights.items():
            shown = "warmup" if weight is None else weight
            lines.append(f"- {strategy_id}: {shown}")
        for book in view.get("books") or []:
            lines.append(
                f"- Simulated book {book['book_id']}: equity {book['final_equity']} "
                f"after {book['event_count']} events"
            )
        lines.append("")
    return "\n".join(lines)


def _csv(payload) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["symbol", "gate", "status", "reason"])
    for symbol, view in payload["symbols"].items():
        for gate in view["gates"]:
            writer.writerow([symbol, gate["gate"], gate["status"], gate["reason"] or ""])
    return buffer.getvalue()


def _signal(conn, query: SignalReport):
    rows = conn.execute("SELECT payload_json FROM commits ORDER BY seq ASC").fetchall()
    for row in rows:
        payload = json.loads(row["payload_json"])
        for observation in payload["observations"]:
            if observation["observation_id"] != query.signal_id:
                continue
            if not observation_visible(observation, query.as_known_at):
                return {
                    "status": "not_visible",
                    "reason": "as_known_at is earlier than the observation",
                    "observation_id": query.signal_id,
                }
            return {
                "status": "visible",
                "commit_id": payload["commit_id"],
                "observation": observation,
            }
    raise ResearchError("NoData", "observation does not exist", {"observation_id": query.signal_id})


def _workspace():
    value = os.environ.get("RESEARCH_WORKSPACE")
    if not value:
        raise ResearchError("WorkspaceUnbound", "RESEARCH_WORKSPACE is required")
    return value
