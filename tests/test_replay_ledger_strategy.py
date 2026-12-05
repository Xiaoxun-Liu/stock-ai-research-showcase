"""Replay visibility, simulated ledger economics, and example strategies."""

from __future__ import annotations

import unittest
from decimal import Decimal
from pathlib import Path
import tempfile

from research.errors import ResearchError
from research.ledger import Ledger, migrate_book, simulate_book
from research.model import RunReport, SignalReport
from research.netguard import NetworkDisabled, install_network_guard, uninstall_network_guard
from research.replay import evaluate_horizons, select_visible
from research.strategy import STRATEGIES, target
from tests.support import bar, bind, business_days, execute, make_bundle, stamp


class ReplayTest(unittest.TestCase):
    def test_missing_target_day_is_null_and_does_not_skip_ahead(self):
        sessions = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08", "2024-01-09", "2024-01-10"]
        calendar = {"certified": True, "evidence_class": "recorded", "sessions": sessions}
        bars = {
            sessions[0]: {"close": "100"},
            sessions[6]: {"close": "999"},
        }
        rows = evaluate_horizons(sessions[0], Decimal("100"), bars, calendar)
        by_horizon = {row["horizon"]: row for row in rows}
        self.assertEqual(by_horizon[5]["reason"], "MissingTargetDay")
        self.assertEqual(by_horizon[5]["target_session"], sessions[5])
        self.assertIsNone(by_horizon[5]["value"])
        self.assertEqual(by_horizon[10]["reason"], "NotMature")
        self.assertIsNone(by_horizon[10]["value"])
        self.assertNotEqual(by_horizon[5]["value"], "8.99")

    def test_select_visible_drops_later_knowledge(self):
        bars = [
            bar("2024-01-02", "10"),
            bar("2024-01-03", "11", known_at="2024-01-04T21:00:00Z"),
            bar("2024-01-04", "12"),
        ]
        visible, excluded = select_visible(bars, "2024-01-03T21:00:00Z")
        self.assertEqual([item["session_date"] for item in visible], ["2024-01-02"])
        self.assertEqual(excluded, 2)

    def test_old_commit_and_as_known_at_hide_later_facts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            early_days = business_days("2024-01-02", 30)
            later_days = business_days("2024-01-02", 45)
            early_bundle = root / "early"
            later_bundle = root / "later"
            make_bundle(early_bundle, early_days, {"SYN-A": [str(80 + i) for i in range(30)]})
            make_bundle(later_bundle, later_days, {"SYN-A": [str(80 + i) for i in range(45)]})
            workspace = root / "ws"
            first = execute(early_bundle, workspace, stamp(early_days[-1]), request_id="early")
            second = execute(later_bundle, workspace, stamp(later_days[-1]), request_id="later")
            with bind(workspace):
                from research.engine import read

                old = read(RunReport(first["commit_id"]))
                new = read(RunReport(second["commit_id"]))
                observation = old["observations"][0]
                hidden = read(SignalReport(observation["observation_id"], "2024-01-02T00:00:00Z"))
                shown = read(SignalReport(observation["observation_id"], observation["known_at"]))
            self.assertEqual(old["symbols"]["SYN-A"]["bar_count"], 30)
            self.assertEqual(new["symbols"]["SYN-A"]["bar_count"], 45)
            self.assertLess(old["symbols"]["SYN-A"]["bar_count"], new["symbols"]["SYN-A"]["bar_count"])
            self.assertEqual(hidden["status"], "not_visible")
            self.assertEqual(shown["status"], "visible")
            self.assertEqual(shown["observation"]["horizons"], observation["horizons"])
            self.assertNotEqual(first["commit_id"], second["commit_id"])

    def test_duplicate_session_blocks_the_symbol(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 4)
            rows = [bar(day, 10 + index) for index, day in enumerate(days)]
            rows.append(bar(days[-1], "99"))
            from research.pipeline import seal_bundle

            seal_bundle(
                root / "bundle",
                bundle_id="dup",
                evidence_class="synthetic",
                calendar={"calendar_id": "t", "certified": False, "sessions": days},
                symbols={"SYN-A": {"name": "A"}},
                series={"SYN-A": rows},
            )
            receipt = execute(root / "bundle", root / "ws", stamp(days[-1]))
            with bind(root / "ws"):
                from research.engine import read

                view = read(RunReport(receipt["commit_id"]))
            self.assertEqual(view["symbols"]["SYN-A"]["decision"], "blocked")
            self.assertIn("DuplicateSession", view["symbols"]["SYN-A"]["reasons"])


class LedgerTest(unittest.TestCase):
    def test_full_investment_partial_sale_rebuild_split_and_dividend(self):
        book = Ledger("example")
        book.deposit("2024-01-02", "10000")
        book.trade_target("1", "50", "0", "0", "2024-01-03", strategy_id="sma-crossover-example")
        self.assertEqual(book.quantity, Decimal("200"))
        self.assertEqual(book.cash, Decimal("0"))
        book.trade_target("0.5", "60", "0", "0", "2024-01-04", strategy_id="sma-crossover-example")
        self.assertEqual(book.quantity, Decimal("100"))
        self.assertEqual(book.cash, Decimal("6000"))
        self.assertEqual(book.realized, Decimal("1000"))
        book.apply_split("2024-01-05", "2", "1")
        self.assertEqual(book.quantity, Decimal("200"))
        self.assertEqual(book.cost_basis, Decimal("5000"))
        book.apply_cash_dividend("2024-01-08", "1")
        self.assertEqual(book.cash, Decimal("6200"))
        rebuilt = Ledger.rebuild("example", book.events)
        self.assertEqual(rebuilt.balances(), book.balances())
        self.assertEqual(rebuilt.events, book.events)

    def test_fee_slippage_and_rejected_buy_keep_cash_non_negative(self):
        book = Ledger("costs")
        book.deposit("2024-01-02", "10000")
        book.trade_target("1", "50", "100", "50", "2024-01-03", strategy_id="rsi-midline-example")
        self.assertGreater(book.fees, 0)
        self.assertGreater(book.slippage, 0)
        self.assertGreaterEqual(book.cash, 0)
        self.assertGreater(book.quantity, 0)
        tiny = Ledger("tiny")
        tiny.deposit("2024-01-02", "100")
        rejected = tiny.trade_target("1", "100", "100", "0", "2024-01-03")
        self.assertEqual(rejected["kind"], "ORDER_REJECTED")
        self.assertEqual(tiny.quantity, Decimal("0"))
        self.assertEqual(tiny.cash, Decimal("100"))

    def test_short_and_migration_are_rejected(self):
        book = Ledger("risk")
        with self.assertRaises(ResearchError) as caught:
            book.emit("SIMULATED_FILL", "2024-01-02", quantity="-1")
        self.assertEqual(caught.exception.code, "LedgerRejected")
        with self.assertRaises(ResearchError) as caught:
            migrate_book()
        self.assertEqual(caught.exception.code, "BookRejected")

    def test_fill_uses_the_open_and_ignores_that_sessions_close(self):
        days = business_days("2023-01-02", 60)
        left = [bar(day, 100 + index, open_=100 + index) for index, day in enumerate(days)]
        right = [dict(item) for item in left]
        right[-1]["close"] = "250"
        left_book = simulate_book("left", left, "sma-crossover-example")
        right_book = simulate_book("right", right, "sma-crossover-example")

        def fills(result):
            return [
                (event["date"], event["detail"].get("side"), event["changes"]["quantity"], event["detail"].get("base_price"))
                for event in result["events"]
                if event["kind"] == "SIMULATED_FILL"
            ]

        self.assertEqual(fills(left_book), fills(right_book))
        self.assertNotEqual(left_book["final_equity"], right_book["final_equity"])


class StrategyTest(unittest.TestCase):
    def test_both_examples_share_the_interface(self):
        closes = [Decimal(index) for index in range(1, 61)]
        weights = {}
        for strategy_id, strategy in STRATEGIES.items():
            self.assertTrue(strategy.strategy_id)
            weights[strategy_id] = target(strategy_id, closes)
            self.assertIn(weights[strategy_id], (Decimal(0), Decimal(1)))
        self.assertEqual(weights["sma-crossover-example"], Decimal(1))
        self.assertEqual(weights["rsi-midline-example"], Decimal(1))
        flat = [Decimal("40")] * 60
        self.assertEqual(target("sma-crossover-example", flat), Decimal(0))
        self.assertEqual(target("rsi-midline-example", flat), Decimal(0))
        with self.assertRaises(ResearchError) as caught:
            target("sma-crossover-example", closes[:10])
        self.assertEqual(caught.exception.code, "BacktestBlocked")
        with self.assertRaises(ResearchError) as caught:
            target("not-a-strategy", closes)
        self.assertEqual(caught.exception.code, "StrategyRejected")


class NetworkGuardTest(unittest.TestCase):
    def test_internet_sockets_are_blocked(self):
        install_network_guard()
        try:
            import socket
            with self.assertRaises(NetworkDisabled):
                socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        finally:
            uninstall_network_guard()


if __name__ == "__main__":
    unittest.main()
