"""Long-only simulated books rebuilt from append-only events.

Fills are simulated. They are not orders, they do not read an account, and
a negative cash balance, short quantity, or negative receivable is rejected.
Replaying the event list must reproduce the same balances.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_FLOOR

from research.errors import ResearchError
from research.strategy import STRATEGIES, VERSION

TRADE_UNIT = Decimal(1)


def number(value) -> Decimal:
    try:
        if isinstance(value, (float, bool)):
            raise ValueError()
        result = Decimal(str(value))
        if not result.is_finite():
            raise ValueError()
        return result
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ResearchError("BacktestRejected", "Expected a finite decimal string or integer") from exc


def text(value: Decimal) -> str:
    return format(value, "f")


@dataclass(frozen=True)
class BookSpec:
    book_id: str
    strategy_id: str
    allocation: str

    def __post_init__(self):
        if not isinstance(self.book_id, str) or not self.book_id or self.book_id == "__reserve__":
            raise ResearchError("BookRejected", "An explicit book identity is required")
        if self.strategy_id not in STRATEGIES:
            raise ResearchError("BookRejected", "Book strategy must be one of the example strategies")
        if number(self.allocation) <= 0:
            raise ResearchError("BookRejected", "Book allocation must be positive")

    def document(self):
        return {
            "book_id": self.book_id,
            "strategy_id": self.strategy_id,
            "allocation": text(number(self.allocation)),
            "mode": "SIMULATED",
            "strategy_version": VERSION,
        }


class Ledger:
    def __init__(self, book_id: str):
        self.book_id = book_id
        self.events = []
        self.cash = Decimal(0)
        self.quantity = Decimal(0)
        self.cost_basis = Decimal(0)
        self.realized = Decimal(0)
        self.receivable = Decimal(0)
        self.fees = Decimal(0)
        self.slippage = Decimal(0)
        self.dividends = Decimal(0)

    def emit(self, kind, day, *, cash=0, quantity=0, cost=0, realized=0, receivable=0, **detail):
        changes = {
            "cash": number(cash),
            "quantity": number(quantity),
            "cost_basis": number(cost),
            "realized": number(realized),
            "receivable": number(receivable),
        }
        if any(getattr(self, key) + changes[key] < 0 for key in ("cash", "quantity", "receivable")):
            raise ResearchError("LedgerRejected", "No negative cash, short position, or receivable is allowed")
        before = self.balances()
        for key, value in changes.items():
            setattr(self, key, getattr(self, key) + value)
        self.fees += number(detail.get("fees", 0))
        self.slippage += number(detail.get("slippage", 0))
        self.dividends += number(detail.get("dividends", 0))
        event = {
            "sequence": len(self.events),
            "book_id": self.book_id,
            "kind": kind,
            "date": day,
            "changes": {key: text(value) for key, value in changes.items()},
            "detail": detail,
            "before": before,
            "after": self.balances(),
        }
        self.events.append(event)
        return event

    def balances(self):
        return {
            key: text(getattr(self, key))
            for key in ("cash", "quantity", "cost_basis", "realized", "receivable")
        }

    def equity(self, price) -> Decimal:
        return self.cash + self.quantity * number(price) + self.receivable

    def deposit(self, day, amount):
        cash = number(amount)
        if cash <= 0:
            raise ResearchError("LedgerRejected", "A deposit must be positive")
        return self.emit("CASH_DEPOSIT", day, cash=cash)

    def apply_split(self, day, numerator, denominator):
        ratio_num = number(numerator)
        ratio_den = number(denominator)
        if ratio_num <= 0 or ratio_den <= 0:
            raise ResearchError("LedgerRejected", "Split terms must be positive")
        if self.quantity == 0:
            return None
        new_quantity = self.quantity * ratio_num / ratio_den
        if new_quantity < 0:
            raise ResearchError("LedgerRejected", "Split cannot create a short")
        delta = new_quantity - self.quantity
        return self.emit(
            "SPLIT",
            day,
            quantity=delta,
            numerator=text(ratio_num),
            denominator=text(ratio_den),
        )

    def apply_cash_dividend(self, day, cash_per_share):
        per_share = number(cash_per_share)
        if per_share < 0:
            raise ResearchError("LedgerRejected", "A cash distribution cannot be negative")
        if self.quantity == 0 or per_share == 0:
            return None
        cash = self.quantity * per_share
        return self.emit("CASH_DIVIDEND", day, cash=cash, dividends=text(cash))

    def trade_target(self, weight, price, fee_bps, slip_bps, day, **refs):
        weight_n, base, fee, slip = map(number, (weight, price, fee_bps, slip_bps))
        if not 0 <= weight_n <= 1 or base <= 0 or not 0 <= fee < 10000 or not 0 <= slip < 10000:
            raise ResearchError("LedgerRejected", "Invalid target, price, or cost assumptions")
        if weight_n == 0:
            delta = -self.quantity
        else:
            # Solve the pre-fee share count that lands on the requested weight.
            change = self.cash * weight_n / base - self.quantity * (1 - weight_n)
            delta = (change / TRADE_UNIT).to_integral_value(rounding=ROUND_DOWN) * TRADE_UNIT
        if delta == 0:
            return None
        execution = base * (1 + slip / 10000 if delta > 0 else 1 - slip / 10000)
        requested = abs(delta)
        if delta > 0:
            unit_cost = TRADE_UNIT * execution * (1 + fee / 10000)
            affordable = (self.cash / unit_cost).to_integral_value(rounding=ROUND_FLOOR) * TRADE_UNIT
            delta = min(delta, affordable)
        if delta == 0:
            return self.emit("ORDER_REJECTED", day, reason="InsufficientCash", **refs)
        charge = abs(delta) * execution * fee / 10000
        if delta > 0:
            basis = delta * execution + charge
        elif weight_n == 0:
            basis = -self.cost_basis
        else:
            basis = self.cost_basis * delta / self.quantity
        realized = Decimal(0) if delta > 0 else -delta * execution - charge + basis
        return self.emit(
            "SIMULATED_FILL",
            day,
            cash=-delta * execution - charge,
            quantity=delta,
            cost=basis,
            realized=realized,
            side="BUY" if delta > 0 else "SELL",
            base_price=text(base),
            execution_price=text(execution),
            fees=text(charge),
            slippage=text(abs(delta) * abs(execution - base)),
            requested_quantity=text(requested),
            resized=abs(delta) != requested,
            execution_time_basis="session_open",
            mode="SIMULATED",
            **refs,
        )

    @classmethod
    def rebuild(cls, book_id: str, events: list[dict]):
        result = cls(book_id)
        for event in events:
            if event["book_id"] != book_id or event["sequence"] != len(result.events):
                raise ResearchError("LedgerRejected", "Book or event sequence mismatch")
            changes = event["changes"]
            rebuilt = result.emit(
                event["kind"],
                event["date"],
                cash=changes["cash"],
                quantity=changes["quantity"],
                cost=changes["cost_basis"],
                realized=changes["realized"],
                receivable=changes["receivable"],
                **event["detail"],
            )
            if event != rebuilt:
                raise ResearchError("LedgerRejected", "Event balances do not reconcile")
        return result


def migrate_book(*_args, **_kwargs):
    raise ResearchError(
        "BookRejected",
        "Strategy migration is not implemented; a loss cannot be moved onto another book",
    )


def simulate_book(book_id, bars, strategy_id, initial_cash="100000", fee_bps="1", slippage_bps="1"):
    """Fill at the next session open from a prefix of earlier closes.

    The decision does not see the execution session's open, high, low, or close.
    """

    from research.strategy import EXAMPLE_NOTE, target

    spec = BookSpec(book_id, strategy_id, "1")
    ordered = sorted(bars, key=lambda bar: bar["session_date"])
    ledger = Ledger(book_id)
    curve = []
    if not ordered:
        return {
            "spec": spec.document(),
            "note": EXAMPLE_NOTE,
            "events": [],
            "balances": ledger.balances(),
            "curve": [],
            "final_equity": None,
        }
    ledger.deposit(ordered[0]["session_date"], initial_cash)
    closes = []
    for index, bar in enumerate(ordered):
        weight = None
        if index > 0:
            try:
                weight = target(strategy_id, closes)
            except ResearchError as exc:
                if exc.code != "BacktestBlocked":
                    raise
                weight = None
            if weight is not None:
                ledger.trade_target(
                    weight,
                    bar["open"],
                    fee_bps,
                    slippage_bps,
                    bar["session_date"],
                    strategy_id=strategy_id,
                )
        closes.append(number(bar["close"]))
        curve.append({
            "session_date": bar["session_date"],
            "equity": text(ledger.equity(bar["close"])),
            "weight": None if weight is None else text(weight),
        })
    return {
        "spec": spec.document(),
        "note": EXAMPLE_NOTE,
        "events": ledger.events,
        "balances": ledger.balances(),
        "curve": curve,
        "final_equity": text(ledger.equity(ordered[-1]["close"])),
    }
