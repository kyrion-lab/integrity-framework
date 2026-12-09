#!/usr/bin/env python3
"""Regression cases for the sentinel defects found by the layer-15 Codex pass.
Each case fails on the code before the fix."""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta

import test_sentinel as ts


class TestSentinelCodexDefects(ts.SentinelBase):

    def test_d1_trace_of_another_hook_does_not_vouch_for_a_dead_one(self):
        self.hook_file("alpha-gate.py")
        cfg = self.settings(["python3 %s" % (self.hooks / "alpha-gate.py")])
        self.journal([("alpha-extra", 1)])
        r = self.run_sentinel(["--settings", str(cfg)])
        cov = [x for x in self.lines_of(r.stdout, "coverage") if "alpha-gate.py" in x]
        self.assertTrue(cov[0].startswith("WARN"), cov)

    def test_d2_same_name_in_two_directories_gives_two_coverage_lines(self):
        other = self.root / "other"
        other.mkdir()
        self.hook_file("alpha-gate.py")
        (other / "alpha-gate.py").write_text(ts.VALID_HOOK, encoding="utf-8")
        cfg = self.settings(["python3 %s" % (self.hooks / "alpha-gate.py"),
                             "python3 %s" % (other / "alpha-gate.py")])
        self.journal([("alpha", 1)])
        r = self.run_sentinel(["--settings", str(cfg)])
        cov = [x for x in self.lines_of(r.stdout, "coverage") if "alpha-gate.py" in x]
        self.assertEqual(len(cov), 2, cov)

    def test_d3_relative_script_path_is_reported_not_inline(self):
        mod = ts.sentinel_module()
        self.assertEqual(mod.script_of("python ./gone.py"), (None, "relative"))
        cfg = self.settings(["python ./gone.py"])
        self.journal([("alpha", 1)])
        r = self.run_sentinel(["--settings", str(cfg)])
        self.assertTrue([x for x in self.lines_of(r.stdout, "script")
                         if x.startswith("WARN") and "relative" in x], r.stdout)

    def test_d4_data_argument_is_not_a_script(self):
        mod = ts.sentinel_module()
        self.assertEqual(mod.script_of("echo /fixture/data.py"), (None, "inline"))
        self.assertEqual(mod.script_of("timeout 5 python3 /s/a-gate.py /d/data.py"),
                         ("/s/a-gate.py", "script"))

    def test_d5_non_string_command_does_not_abort_the_audit(self):
        path = self.root / "settings.json"
        path.write_text(json.dumps({"hooks": {"PreToolUse": [
            {"hooks": [{"type": "command", "command": 42}]}]}}), encoding="utf-8")
        self.journal([("alpha", 1)])
        r = self.run_sentinel(["--settings", str(path), "--strict"])
        self.assertIn("VERDICT", r.stdout, r.stderr)

    def test_d6_null_last_line_is_not_a_valid_journal(self):
        self.stats.write_text("null\n", encoding="utf-8")
        cfg = self.settings([])
        r = self.run_sentinel(["--settings", str(cfg)])
        j = self.lines_of(r.stdout, "journal")
        self.assertTrue(j[0].startswith("FAIL"), j)

    def test_d7_the_sentinel_own_line_does_not_keep_the_journal_fresh(self):
        stale = (datetime.now() - timedelta(hours=72)).isoformat(timespec="seconds")
        self.stats.write_text(
            json.dumps({"ts": stale, "hook": "alpha", "result": "pass"}) + "\n"
            + json.dumps({"ts": datetime.now().isoformat(timespec="seconds"),
                          "hook": "sentinel", "result": "observe"}) + "\n",
            encoding="utf-8")
        cfg = self.settings([])
        r = self.run_sentinel(["--settings", str(cfg)])
        j = self.lines_of(r.stdout, "journal")
        self.assertFalse(j[0].startswith("OK"), j)

    def test_d8_unwritable_report_dir_is_said_and_strict_fails(self):
        blocker = self.root / "blocker"
        blocker.write_text("x", encoding="utf-8")
        self.hook_file("alpha-gate.py")
        cfg = self.settings(["python3 %s" % (self.hooks / "alpha-gate.py")])
        self.journal([("alpha", 1)])
        r = self.run_sentinel(["--settings", str(cfg), "--report-dir", str(blocker),
                               "--quiet", "--strict"])
        self.assertIn("NOT written", r.stderr)
        self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
