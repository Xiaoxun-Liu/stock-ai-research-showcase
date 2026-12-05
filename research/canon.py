"""Canonical JSON, content hashes, and explicit UTC timestamps.

Prices enter the runtime as decimal text. A binary float is never accepted
as a price, and non-finite JSON constants are rejected.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_EVEN, getcontext

from research.errors import ResearchError

getcontext().prec = 34
getcontext().rounding = ROUND_HALF_EVEN

_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class DecimalUnsafe(ResearchError):
    def __init__(self, message, details=None):
        super().__init__("DecimalUnsafe", message, details)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(obj) -> bytes:
    return json.dumps(
        obj,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def digest_obj(obj) -> str:
    return sha256_bytes(canonical(obj))


def loads(text: str | bytes):
    if isinstance(text, bytes):
        text = text.decode("utf-8")
    try:
        return json.loads(text, parse_float=_reject_float, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise ResearchError("SchemaRejected", "JSON decode failed", {"error": str(exc)}) from exc


def _reject_float(token):
    raise DecimalUnsafe(
        "JSON numbers are not accepted; write prices and amounts as decimal strings",
        {"token": token},
    )


def _reject_constant(token):
    raise DecimalUnsafe(f"non-finite JSON constant: {token}")


def decimal_string(value, field: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, str):
        raise DecimalUnsafe(f"{field} must be a decimal string")
    try:
        number = Decimal(value)
    except Exception as exc:
        raise DecimalUnsafe(f"{field} is not a decimal string", {"value": value}) from exc
    if not number.is_finite():
        raise DecimalUnsafe(f"{field} is not finite")
    return number


def positive_price(value, field: str) -> Decimal:
    number = decimal_string(value, field)
    if number <= 0:
        raise ResearchError("BadPrice", f"{field} must be positive", {"value": value})
    return number


def text_decimal(value: Decimal) -> str:
    return format(value, "f")


def parse_explicit_utc(value: str) -> datetime:
    if not isinstance(value, str) or _UTC.match(value) is None:
        raise ResearchError(
            "TimeRejected",
            "timestamp must be explicit UTC RFC3339 with a Z or +00:00 suffix",
            {"value": value},
        )
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        raise ResearchError("TimeRejected", "timestamp is missing a timezone", {"value": value})
    return parsed.astimezone(timezone.utc)


def require_session_date(value, field="session_date") -> str:
    if not isinstance(value, str) or _DAY.match(value) is None:
        raise ResearchError("SchemaRejected", f"{field} must be YYYY-MM-DD", {"value": value})
    datetime.strptime(value, "%Y-%m-%d")
    return value


def cutoff_session(cutoff: str) -> str:
    return parse_explicit_utc(cutoff).date().isoformat()
