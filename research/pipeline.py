"""Read-only evidence intake.

The host is responsible for capturing market data. This module only reads a
bundle directory, checks content hashes, and returns decimal-string bars.
It does not open a socket and it does not accept a broker client.
"""

from __future__ import annotations

import json
from pathlib import Path

from research.canon import (
    digest_obj,
    loads,
    parse_explicit_utc,
    require_session_date,
    sha256_bytes,
)
from research.errors import ResearchError
from research.quality import lineage_key, payload_identity

_REQUIRED_BAR = ("session_date", "open", "high", "low", "close", "known_at")


def seal_bundle(root, *, bundle_id, evidence_class, calendar, symbols, series, adjustment="none"):
    """Write a bundle whose manifest hashes match the artifact bytes."""

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    artifacts = []
    for symbol in sorted(series):
        relative = f"bars/{symbol}.json"
        document = {
            "symbol": symbol,
            "adjustment": adjustment,
            "bars": list(series[symbol]),
        }
        raw = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
        artifacts.append({"path": relative, "sha256": sha256_bytes(raw), "role": "daily-bars"})
    manifest = {
        "bundle_id": bundle_id,
        "evidence_class": evidence_class,
        "symbols": {symbol: symbols[symbol] for symbol in sorted(symbols)},
        "calendar": calendar,
        "artifacts": artifacts,
    }
    raw_manifest = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    (root / "manifest.json").write_bytes(raw_manifest)
    return manifest


def load_bundle(root: str) -> dict:
    root_path = Path(root).resolve()
    manifest_path = root_path / "manifest.json"
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise ResearchError("NoData", "bundle manifest is missing")
    manifest_bytes = manifest_path.read_bytes()
    manifest = loads(manifest_bytes)
    if not isinstance(manifest, dict):
        raise ResearchError("SchemaRejected", "manifest must be an object")
    evidence_class = manifest.get("evidence_class")
    if evidence_class not in {"synthetic", "recorded"}:
        raise ResearchError("SchemaRejected", "evidence_class must be synthetic or recorded")
    artifacts = []
    for item in manifest.get("artifacts") or []:
        if not isinstance(item, dict) or "path" not in item or "sha256" not in item:
            raise ResearchError("SchemaRejected", "artifact entry needs path and sha256")
        path = _contain(root_path, item["path"])
        data = path.read_bytes()
        digest = sha256_bytes(data)
        if digest != item["sha256"]:
            raise ResearchError(
                "HashMismatch",
                "artifact bytes do not match the manifest",
                {"path": item["path"], "expected": item["sha256"], "actual": digest},
            )
        artifacts.append({
            "path": item["path"],
            "sha256": digest,
            "bytes": data,
            "doc": loads(data),
            "role": item.get("role") or "daily-bars",
        })
    if not artifacts:
        raise ResearchError("NoData", "bundle has no artifacts")
    calendar = manifest.get("calendar")
    if calendar is not None and not isinstance(calendar, dict):
        raise ResearchError("SchemaRejected", "calendar must be an object when present")
    input_root = digest_obj({
        "artifacts": [{"path": item["path"], "sha256": item["sha256"]} for item in artifacts],
        "calendar": calendar,
        "evidence_class": evidence_class,
    })
    return {
        "root": str(root_path),
        "manifest": manifest,
        "artifacts": artifacts,
        "calendar": calendar,
        "evidence_class": evidence_class,
        "input_root": input_root,
        "symbols": dict(manifest.get("symbols") or {}),
    }


def parse_bars(loaded: dict) -> list[dict]:
    bars = []
    for artifact in loaded["artifacts"]:
        doc = artifact["doc"]
        if not isinstance(doc, dict):
            raise ResearchError("SchemaRejected", "bar artifact must be an object", {"path": artifact["path"]})
        symbol = doc.get("symbol")
        if not isinstance(symbol, str) or not symbol:
            raise ResearchError("SchemaRejected", "bar artifact needs a symbol", {"path": artifact["path"]})
        file_adjustment = doc["adjustment"] if "adjustment" in doc else "unknown"
        if not isinstance(file_adjustment, str):
            raise ResearchError("SchemaRejected", "adjustment must be a string", {"path": artifact["path"]})
        rows = doc.get("bars")
        if not isinstance(rows, list):
            raise ResearchError("SchemaRejected", "bars must be a list", {"path": artifact["path"]})
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ResearchError("SchemaRejected", "bar row must be an object", {"path": artifact["path"]})
            for field in _REQUIRED_BAR:
                if field not in row:
                    raise ResearchError(
                        "SchemaRejected",
                        f"bar is missing {field}",
                        {"path": artifact["path"], "index": index},
                    )
            session_date = require_session_date(row["session_date"])
            known_at = row["known_at"]
            if known_at is not None:
                parse_explicit_utc(known_at)
            adjustment = row["adjustment"] if "adjustment" in row else file_adjustment
            bar = {
                "symbol": symbol,
                "session_date": session_date,
                "open": row["open"],
                "high": row["high"],
                "low": row["low"],
                "close": row["close"],
                "volume": row["volume"] if "volume" in row else None,
                "adjustment": adjustment,
                "known_at": known_at,
                "source_path": artifact["path"],
            }
            bars.append(bar)
    return bars


def index_bars(bars: list[dict]) -> list[dict]:
    indexed = []
    for bar in bars:
        payload = payload_identity(bar)
        indexed.append({
            **bar,
            "lineage_key": lineage_key(bar["symbol"], bar["session_date"]),
            "payload_hash": digest_obj(payload),
            "payload": payload,
        })
    return indexed


def _contain(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or relative == "" or relative.startswith(("/", "\\")):
        raise ResearchError("Rejected", "artifact path must be relative", {"path": relative})
    if "\\" in relative or any(part == ".." for part in Path(relative).parts):
        raise ResearchError("Rejected", "artifact path escapes the bundle", {"path": relative})
    path = (root / relative).resolve()
    if path != root and root not in path.parents:
        raise ResearchError("Rejected", "artifact path escapes the bundle", {"path": relative})
    if path.is_symlink():
        raise ResearchError("Rejected", "artifact symlinks are not accepted", {"path": relative})
    if not path.is_file():
        raise ResearchError("NoData", "artifact file is missing", {"path": relative})
    return path
