"""Public request and query values. Callers use run and read only."""

from __future__ import annotations

from dataclasses import dataclass

from research.canon import parse_explicit_utc
from research.errors import ResearchError


def _token(value, field):
    if not isinstance(value, str) or value == "" or any(ch in value for ch in "/\\\n\r\x00"):
        raise ResearchError("Rejected", f"{field} is empty or contains a path separator")
    if len(value) > 128:
        raise ResearchError("Rejected", f"{field} is longer than 128 characters")
    return value


@dataclass(frozen=True)
class EvidenceBundleRef:
    """Path of an immutable evidence bundle. Not a broker connection."""

    root: str


@dataclass(frozen=True)
class RequestContext:
    request_id: str
    frozen_decision_cutoff: str
    decision_session: str = "unknown"

    def __post_init__(self):
        _token(self.request_id, "request_id")
        parse_explicit_utc(self.frozen_decision_cutoff)
        session = self.decision_session
        if session is None or session == "":
            object.__setattr__(self, "decision_session", "unknown")
            session = "unknown"
        if not isinstance(session, str) or any(ch in session for ch in "\n\r\x00"):
            raise ResearchError("Rejected", "decision_session is not an explicit token")


@dataclass(frozen=True)
class Bootstrap:
    """Import evidence without creating a live observation."""

    namespace: str
    context: RequestContext

    def __post_init__(self):
        _token(self.namespace, "namespace")
        if not isinstance(self.context, RequestContext):
            raise ResearchError("Rejected", "Bootstrap requires RequestContext")


@dataclass(frozen=True)
class Replay:
    """Re-read a frozen cutoff. Replay cannot promote history into a live observation."""

    namespace: str
    context: RequestContext

    def __post_init__(self):
        _token(self.namespace, "namespace")
        if not isinstance(self.context, RequestContext):
            raise ResearchError("Rejected", "Replay requires RequestContext")


@dataclass(frozen=True)
class LiveTick:
    """Ask for live observations. The runtime still refuses when the permit is not live."""

    namespace: str
    context: RequestContext

    def __post_init__(self):
        _token(self.namespace, "namespace")
        if not isinstance(self.context, RequestContext):
            raise ResearchError("Rejected", "LiveTick requires RequestContext")


@dataclass(frozen=True)
class RunReport:
    commit_id: str


@dataclass(frozen=True)
class SymbolReport:
    symbol: str
    commit_id: str


@dataclass(frozen=True)
class SignalReport:
    signal_id: str
    as_known_at: str

    def __post_init__(self):
        parse_explicit_utc(self.as_known_at)


@dataclass(frozen=True)
class ExportReport:
    commit_id: str
    format: str = "json"

    def __post_init__(self):
        if self.format not in {"json", "markdown", "csv"}:
            raise ResearchError("Rejected", "export format must be json, markdown, or csv")
