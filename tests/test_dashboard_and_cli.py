"""Dashboard generation and the command-line entry point."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class DashboardAndCliTest(unittest.TestCase):
    def test_demo_script_writes_synthetic_pngs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = os.environ.copy()
            previous = env.pop("RESEARCH_WORKSPACE", None)
            completed = subprocess.run(
                [sys.executable, "scripts/dashboard_demo.py",
                 "--bundle", str(root / "bundle"),
                 "--workspace", str(root / "ws"),
                 "--output", str(root / "images")],
                cwd=ROOT,
                env=env,
                check=False,
                text=True,
                capture_output=True,
            )
            if previous is not None:
                os.environ["RESEARCH_WORKSPACE"] = previous
            self.assertEqual(completed.returncode, 0, completed.stderr)
            for name in ("daily_dashboard.png", "weekly_dashboard.png"):
                image = root / "images" / name
                self.assertGreater(image.stat().st_size, 20_000)
                self.assertTrue(image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertIn("Live observations: 0", completed.stdout)

    def test_cli_run_and_markdown_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT)
            env.pop("RESEARCH_WORKSPACE", None)
            from tests.support import business_days, make_bundle, stamp

            days = business_days("2024-02-01", 8)
            bundle = root / "bundle"
            make_bundle(bundle, days, {"SYN-A": [str(20 + i) for i in range(8)]})
            workspace = root / "ws"
            completed = subprocess.run(
                [sys.executable, "-m", "research", "run",
                 "--bundle", str(bundle),
                 "--workspace", str(workspace),
                 "--namespace", "demo",
                 "--request-id", "cli-1",
                 "--cutoff", stamp(days[-1]),
                 "--intent", "bootstrap"],
                cwd=ROOT,
                env=env,
                check=False,
                text=True,
                capture_output=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            receipt = json.loads(completed.stdout)
            self.assertEqual(receipt["live_event_count"], 0)
            self.assertEqual(receipt["market_call_success_rate"], "not_applicable")
            read = subprocess.run(
                [sys.executable, "-m", "research", "read",
                 "--workspace", str(workspace),
                 "--commit", receipt["commit_id"],
                 "--format", "markdown"],
                cwd=ROOT,
                env=env,
                check=False,
                text=True,
                capture_output=True,
            )
            self.assertEqual(read.returncode, 0, read.stderr)
            self.assertIn("Live observations: 0", read.stdout)
            self.assertIn("SYN-A", read.stdout)
            self.assertIn("textbook", read.stdout.lower())


if __name__ == "__main__":
    unittest.main()
