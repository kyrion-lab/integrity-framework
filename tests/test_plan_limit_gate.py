#!/usr/bin/env python3
"""Tests for adapters/claude-code/hooks/plan-limit-gate.py (zero network, subprocess + stdin)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "adapters" / "claude-code" / "hooks" / "plan-limit-gate.py"


class TestPlanLimitGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.usage = self.root / "usage.json"
        self.env = {"HARNESS_GATE_STATS": str(self.root / "stats.jsonl"),
                    "HARNESS_STATE_DIR": str(self.root / "state"),
                    "HARNESS_USAGE_FILE": str(self.usage)}

    def tearDown(self):
        self.tmp.cleanup()

    def reading(self, *pcts, age_s=10, as_epoch=False):
        t = datetime.now(timezone.utc) - timedelta(seconds=age_s)
        stamp = t.timestamp() if as_epoch else t.isoformat()
        self.usage.write_text(json.dumps({"read_at": stamp, "bars": [
            {"name": n, "pct": p} for n, p in zip(("five_hour", "seven_day"), pcts)]}))

    def run_hook(self, tool="Agent", env=None):
        e = dict(os.environ)
        for leak in ("HARNESS_PLAN_STOP_PCT", "HARNESS_USAGE_MAX_AGE", "HARNESS_PLAN_LIMIT_GATE_DISABLE",
                     "HARNESS_USAGE_FILE", "HARNESS_STATE_DIR", "HARNESS_GATE_STATS"):
            e.pop(leak, None)
        e.update(self.env)
        e.update(env or {})
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_name": tool, "tool_input": {}}),
                              capture_output=True, text=True, env=e, timeout=30)

    def last_stat(self):
        return json.loads((self.root / "stats.jsonl").read_text().strip().splitlines()[-1])

    def test_below_stop_line_passes(self):
        self.reading(94.9, 40)
        self.assertEqual(self.run_hook().returncode, 0)
        self.assertEqual(self.last_stat()["result"], "pass")

    def test_any_bar_at_the_line_refuses_with_four_parts(self):
        for pcts in ((95, 10), (10, 99.5)):
            with self.subTest(pcts=pcts):
                self.reading(*pcts)
                r = self.run_hook("Task")
                self.assertEqual(r.returncode, 2, r.stderr)
        for part in ("95%", "no new sub-agent", "reset", "HARNESS_PLAN_STOP_PCT"):
            self.assertIn(part, r.stderr)
        self.assertEqual(self.last_stat()["result"], "block")

    def test_epoch_timestamp_accepted(self):
        self.reading(97, 1, as_epoch=True)
        self.assertEqual(self.run_hook().returncode, 2)

    def test_only_agent_tools_are_gated(self):
        self.reading(100, 100)
        for tool in ("Bash", "Read", "Edit", "Write"):
            with self.subTest(tool=tool):
                self.assertEqual(self.run_hook(tool).returncode, 0)

    def test_env_stop_line(self):
        self.reading(80, 10)
        self.assertEqual(self.run_hook().returncode, 0)
        self.assertEqual(self.run_hook(env={"HARNESS_PLAN_STOP_PCT": "75"}).returncode, 2)

    def test_stale_reading_never_blocks_and_says_so(self):
        self.reading(99, 99, age_s=4000)
        r = self.run_hook()
        self.assertEqual(r.returncode, 0)
        self.assertIn("min old", r.stderr)
        self.assertEqual(self.last_stat()["reason"], "stale")
        self.assertEqual(self.run_hook(env={"HARNESS_USAGE_MAX_AGE": "9999"}).returncode, 2)

    def test_fail_open_cases(self):
        self.assertEqual(self.run_hook().returncode, 0)  # no file
        self.assertEqual(self.last_stat()["result"], "non-mesure")
        for body in ("not json", "{}", '{"read_at": "x", "bars": []}', '{"read_at": %d, "bars": [{"pct": "a"}]}' % time.time()):
            with self.subTest(body=body):
                self.usage.write_text(body)
                self.assertEqual(self.run_hook().returncode, 0)
        r = subprocess.run([sys.executable, str(HOOK)], input="garbage", capture_output=True, text=True,
                           env={**os.environ, **self.env}, timeout=30)
        self.assertEqual(r.returncode, 0)

    def test_kill_switch(self):
        self.reading(100, 100)
        r = self.run_hook(env={"HARNESS_PLAN_LIMIT_GATE_DISABLE": "1"})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "skip-disabled")


    def test_out_of_range_pct_is_a_malformed_reading(self):
        for pct in (101, -1, 1e9):
            with self.subTest(pct=pct):
                self.reading(pct)
                self.assertEqual(self.run_hook().returncode, 0)
                self.assertEqual(self.last_stat()["result"], "non-mesure")

    def test_future_reading_never_blocks(self):
        self.reading(99, age_s=-86400)
        self.assertEqual(self.run_hook().returncode, 0)
        self.assertEqual(self.last_stat()["result"], "non-mesure")
        self.reading(99, age_s=-5)  # a few seconds of clock skew is still fresh
        self.assertEqual(self.run_hook().returncode, 2)


if __name__ == "__main__":
    unittest.main()
