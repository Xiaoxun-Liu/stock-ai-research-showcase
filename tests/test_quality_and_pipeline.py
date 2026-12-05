"""Quality gates, intake checks, and the single-writer commit."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from research.errors import ResearchError
from research.model import RunReport
from research.pipeline import seal_bundle
from research.store import WriterLock, open_reader
from tests.support import bind, business_days, execute, make_bundle, stamp

ROOT = Path(__file__).resolve().parents[1]


class QualityPipelineTest(unittest.TestCase):
    def test_hash_mismatch_commits_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 5)
            bundle = root / "bundle"
            workspace = root / "ws"
            make_bundle(bundle, days, {"SYN-A": ["10", "11", "12", "13", "14"]})
            target = next((bundle / "bars").iterdir())
            target.write_bytes(target.read_bytes() + b" ")
            with self.assertRaises(ResearchError) as caught:
                execute(bundle, workspace, stamp(days[-1]))
            self.code = caught.exception.code
            self.assertEqual(caught.exception.code, "HashMismatch")
            self.assertFalse((workspace / "canonical.sqlite").exists())
            self.assertIn("HashMismatch", (workspace / "rejections.jsonl").read_text(encoding="utf-8"))

    def test_json_number_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "bundle"
            raw = b'{"adjustment":"none","bars":[{"close":10.5,"high":"12","known_at":"2024-01-02T21:00:00Z","low":"9","open":"10","session_date":"2024-01-02"}],"symbol":"SYN-A"}'
            seal_bundle(
                bundle,
                bundle_id="bad",
                evidence_class="synthetic",
                calendar={"calendar_id": "t", "certified": False, "sessions": ["2024-01-02"]},
                symbols={"SYN-A": {"name": "Series A"}},
                series={"SYN-A": []},
            )
            path = bundle / "bars" / "SYN-A.json"
            path.write_bytes(raw)
            digest = __import__("hashlib").sha256(raw).hexdigest()
            manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
            manifest["artifacts"][0]["sha256"] = digest
            (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(ResearchError) as caught:
                execute(bundle, Path(tmp) / "ws", "2024-01-02T21:00:00Z")
            self.assertEqual(caught.exception.code, "DecimalUnsafe")

    def test_path_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "bundle"
            days = business_days("2024-01-02", 3)
            make_bundle(bundle, days, {"SYN-A": ["10", "11", "12"]})
            manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
            manifest["artifacts"][0]["path"] = "../outside.json"
            (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(ResearchError) as caught:
                execute(bundle, Path(tmp) / "ws", stamp(days[-1]))
            self.assertEqual(caught.exception.code, "Rejected")

    def test_bad_price_blocks_only_that_symbol(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 4)
            bundle = root / "bundle"
            series_days = days
            from research.pipeline import seal_bundle
            from tests.support import bar

            good = [bar(day, 20 + index) for index, day in enumerate(series_days)]
            bad = [bar(day, 30 + index) for index, day in enumerate(series_days)]
            bad[-1]["high"] = "1"
            bad[-1]["low"] = "2"
            seal_bundle(
                bundle,
                bundle_id="unit",
                evidence_class="synthetic",
                calendar={"calendar_id": "t", "certified": False, "sessions": days},
                symbols={"SYN-A": {"name": "A"}, "SYN-B": {"name": "B"}},
                series={"SYN-A": good, "SYN-B": bad},
            )
            receipt = execute(bundle, root / "ws", stamp(days[-1]))
            self.assertIn("SYN-B", receipt["paused_symbols"])
            self.assertNotIn("SYN-A", receipt["paused_symbols"])
            with bind(root / "ws"):
                from research.engine import read

                view = read(RunReport(receipt["commit_id"]))
            self.assertEqual(view["symbols"]["SYN-A"]["decision"], "descriptive_ready")
            self.assertEqual(view["symbols"]["SYN-B"]["decision"], "blocked")
            self.assertIn("BadPrice", view["symbols"]["SYN-B"]["reasons"])

    def test_unknown_adjustment_blocks_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 6)
            bundle = root / "bundle"
            make_bundle(bundle, days, {"SYN-A": [str(10 + i) for i in range(6)]}, adjustment="unknown")
            receipt = execute(bundle, root / "ws", stamp(days[-1]))
            with bind(root / "ws"):
                from research.engine import read

                view = read(RunReport(receipt["commit_id"]))
            self.assertEqual(view["symbols"]["SYN-A"]["decision"], "blocked")
            self.assertIn("AdjustmentUnknown", view["symbols"]["SYN-A"]["reasons"])
            self.assertIsNone(view["symbols"]["SYN-A"]["indicators"])
            self.assertEqual(view["ledger"]["books"], [])

    def test_future_bar_is_excluded_from_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 8)
            full = root / "full"
            short = root / "short"
            closes = [str(50 + i) for i in range(8)]
            make_bundle(full, days, {"SYN-A": closes})
            make_bundle(short, days[:-1], {"SYN-A": closes[:-1]})
            cutoff = stamp(days[-2])
            receipt = execute(full, root / "ws-full", cutoff, request_id="future-1")
            other = execute(short, root / "ws-short", cutoff, request_id="future-1")
            with bind(root / "ws-full"):
                from research.engine import read

                view = read(RunReport(receipt["commit_id"]))
            with bind(root / "ws-short"):
                from research.engine import read

                baseline = read(RunReport(other["commit_id"]))
            self.assertEqual(view["excluded_future_bars"], 1)
            self.assertEqual(view["symbols"]["SYN-A"]["bar_count"], 7)
            self.assertEqual(
                view["symbols"]["SYN-A"]["indicators"],
                baseline["symbols"]["SYN-A"]["indicators"],
            )

    def test_revision_keeps_both_payloads_and_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 6)
            first = root / "first"
            second = root / "second"
            workspace = root / "ws"
            make_bundle(first, days, {"SYN-A": ["10", "11", "12", "13", "14", "15"]})
            changed = ["10", "11", "12", "13", "14", "99"]
            make_bundle(second, days, {"SYN-A": changed})
            original = execute(first, workspace, stamp(days[-1]), request_id="rev-1")
            revised = execute(second, workspace, stamp(days[-1]), request_id="rev-2")
            with bind(workspace):
                from research.engine import read

                old = read(RunReport(original["commit_id"]))
                new = read(RunReport(revised["commit_id"]))
            self.assertEqual(old["symbols"]["SYN-A"]["decision"], "descriptive_ready")
            self.assertEqual(old["symbols"]["SYN-A"]["last_session"], days[-1])
            self.assertEqual(new["symbols"]["SYN-A"]["decision"], "blocked")
            self.assertIn("RevisionConflict", new["symbols"]["SYN-A"]["reasons"])
            conn = open_reader(workspace)
            try:
                hashes = {row[0] for row in conn.execute("SELECT DISTINCT payload_hash FROM bar_versions")}
            finally:
                conn.close()
            self.assertGreaterEqual(len(hashes), 2)

    def test_identical_reimport_is_not_a_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 5)
            bundle = root / "bundle"
            make_bundle(bundle, days, {"SYN-A": ["10", "11", "12", "13", "14"]})
            execute(bundle, root / "ws", stamp(days[-1]), request_id="same-1")
            receipt = execute(bundle, root / "ws", stamp(days[-1]), request_id="same-2")
            with bind(root / "ws"):
                from research.engine import read

                view = read(RunReport(receipt["commit_id"]))
            self.assertEqual(view["symbols"]["SYN-A"]["decision"], "descriptive_ready")
            self.assertNotIn("RevisionConflict", view["symbols"]["SYN-A"]["reasons"])

    def test_idempotent_command_does_not_append(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 5)
            bundle = root / "bundle"
            make_bundle(bundle, days, {"SYN-A": ["10", "11", "12", "13", "14"]})
            first = execute(bundle, root / "ws", stamp(days[-1]))
            second = execute(bundle, root / "ws", stamp(days[-1]))
            self.assertFalse(first["replayed_command"])
            self.assertTrue(second["replayed_command"])
            self.assertEqual(first["commit_id"], second["commit_id"])
            with bind(root / "ws"):
                from research.engine import workspace_commit_count

                self.assertEqual(workspace_commit_count(), 1)

    def test_reader_cannot_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 4)
            bundle = root / "bundle"
            make_bundle(bundle, days, {"SYN-A": ["10", "11", "12", "13"]})
            execute(bundle, root / "ws", stamp(days[-1]))
            conn = open_reader(root / "ws")
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("DELETE FROM commits")
            finally:
                conn.close()

    def test_second_writer_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "ws"
            ready = root / "ready"
            release = root / "release"
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT)
            process = subprocess.Popen(
                [sys.executable, "-c",
                 "from research.store import hold_writer; import sys; hold_writer(sys.argv[1], sys.argv[2], sys.argv[3])",
                 str(workspace), str(ready), str(release)],
                env=env,
            )
            try:
                for _ in range(100):
                    if ready.exists():
                        break
                    process.poll()
                    if process.returncode is not None:
                        self.fail("lock holder exited early")
                    import time
                    time.sleep(0.05)
                with self.assertRaises(ResearchError) as caught:
                    WriterLock(workspace).acquire()
                self.assertEqual(caught.exception.code, "WriterRejected")
            finally:
                release.write_text("go", encoding="utf-8")
                process.wait(timeout=10)

    def test_synthetic_live_intent_cannot_promote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 40)
            bundle = root / "bundle"
            closes = [str(100 + i) for i in range(40)]
            make_bundle(bundle, days, {"SYN-A": closes}, evidence_class="synthetic", certified=True)
            receipt = execute(bundle, root / "ws", stamp(days[-1]), intent="live", request_id="live-synth")
            with bind(root / "ws"):
                from research.engine import read

                view = read(RunReport(receipt["commit_id"]))
            self.assertEqual(receipt["live_event_count"], 0)
            self.assertEqual(view["symbols"]["SYN-A"]["decision"], "descriptive_ready")
            self.assertTrue(view["observations"])
            self.assertTrue(all(item["mode"] == "simulated" for item in view["observations"]))
            self.assertTrue(all(
                row["reason"] == "CalendarUncertified" and row["value"] is None
                for item in view["observations"] for row in item["horizons"]
            ))

    def test_recorded_live_measures_without_skipping_a_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            days = business_days("2024-01-02", 40)
            bundle = root / "bundle"
            closes = [str(100 + i) for i in range(40)]
            make_bundle(
                bundle, days, {"SYN-A": closes},
                evidence_class="recorded", certified=True,
            )
            live = execute(bundle, root / "live", stamp(days[-1]), intent="live", request_id="live-recorded")
            boot = execute(bundle, root / "boot", stamp(days[-1]), intent="bootstrap", request_id="boot-recorded")
            with bind(root / "live"):
                from research.engine import read

                view = read(RunReport(live["commit_id"]))
            with bind(root / "boot"):
                from research.engine import read

                parked = read(RunReport(boot["commit_id"]))
            self.assertEqual(view["symbols"]["SYN-A"]["decision"], "live_ready")
            self.assertGreater(view["live_event_count"], 0)
            self.assertTrue(all(item["mode"] == "live" for item in view["observations"]))
            measured = [
                row for item in view["observations"] for row in item["horizons"] if row["reason"] == "Measured"
            ]
            self.assertTrue(measured)
            for item in view["observations"]:
                for row in item["horizons"]:
                    if row["reason"] != "Measured":
                        self.assertIsNone(row["value"])
                        continue
                    self.assertNotEqual(row["target_session"], item["session_date"])
                    expected = (Decimal_close(row["target_session"], days, closes) / Decimal_close(item["session_date"], days, closes)) - 1
                    self.assertEqual(row["value"], format(expected, "f"))
            self.assertEqual(parked["live_event_count"], 0)
            self.assertTrue(all(item["mode"] == "simulated" for item in parked["observations"]))


def Decimal_close(day, days, closes):
    from decimal import Decimal
    return Decimal(closes[days.index(day)])


if __name__ == "__main__":
    unittest.main()
