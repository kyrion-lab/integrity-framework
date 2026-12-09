#!/usr/bin/env python3
"""Tests for adapters/claude-code/hooks/relaunch-threshold-gate.py (zero network, subprocess + stdin)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "adapters" / "claude-code" / "hooks" / "relaunch-threshold-gate.py"


class TestRelaunchThresholdGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.session = self.root / "main.jsonl"
        self.env = {"HARNESS_GATE_STATS": str(self.root / "stats.jsonl"),
                    "HARNESS_STATE_DIR": str(self.root / "state")}

    def tearDown(self):
        self.tmp.cleanup()

    def ctx(self, tokens):
        use = {"input_tokens": 5, "cache_read_input_tokens": tokens - 5, "cache_creation_input_tokens": 0}
        self.session.write_text(json.dumps({"type": "assistant", "message": {"usage": use}}) + "\n")

    def run_hook(self, tool, tin, agent=None, env=None):
        payload = {"tool_name": tool, "tool_input": tin, "transcript_path": str(self.session)}
        if agent:
            payload["agent_id"] = agent
        e = dict(os.environ)
        for leak in ("HARNESS_RELAUNCH_THRESHOLD", "HARNESS_RELAUNCH_GRACE", "HARNESS_RELAUNCH_THRESHOLD_GATE_DISABLE",
                     "HARNESS_STATE_DIR", "HARNESS_GATE_STATS"):
            e.pop(leak, None)
        e.update(self.env)
        e.update(env or {})
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                              capture_output=True, text=True, env=e, timeout=30)

    def last_stat(self):
        return json.loads((self.root / "stats.jsonl").read_text().strip().splitlines()[-1])

    def test_below_threshold_launches_pass(self):
        self.ctx(149_000)
        self.assertEqual(self.run_hook("Agent", {"prompt": "go"}).returncode, 0)
        self.assertEqual(self.run_hook("Bash", {"command": "claude -p 'x'"}).returncode, 0)
        self.assertEqual(self.last_stat()["result"], "pass")

    def test_above_threshold_launches_refused_with_four_parts(self):
        self.ctx(160_000)
        for tool, tin in (("Agent", {"prompt": "go"}), ("Task", {"prompt": "go"}),
                          ("Bash", {"command": "claude -p 'do it'"}),
                          ("Bash", {"command": "cd /w; claude --print x"}),
                          ("Bash", {"command": "FOO=1 bash /usr/bin/claude -p x"}),
                          ("Bash", {"command": "echo hi\nclaude -p x"})):
            with self.subTest(tool=tool, tin=tin):
                r = self.run_hook(tool, tin)
                self.assertEqual(r.returncode, 2, r.stderr)
        r = self.run_hook("Agent", {"prompt": "go"})
        for part in ("160k", "150k", "handoff", "HARNESS_RELAUNCH_THRESHOLD"):
            self.assertIn(part, r.stderr)
        self.assertEqual(self.last_stat()["result"], "block")

    def test_other_work_still_passes_above_threshold(self):
        self.ctx(300_000)
        for tool, tin in (("Read", {"file_path": "/x"}), ("Edit", {"file_path": "/x"}),
                          ("Bash", {"command": "git commit -m x"}), ("Bash", {"command": "echo claude -p"}),
                          ("Bash", {"command": "grep claude -p file"}), ("Write", {"file_path": "/h.md"})):
            with self.subTest(tool=tool, tin=tin):
                self.assertEqual(self.run_hook(tool, tin).returncode, 0)

    def test_env_threshold_and_grace(self):
        self.ctx(60_000)
        self.assertEqual(self.run_hook("Agent", {}, env={"HARNESS_RELAUNCH_THRESHOLD": "50000"}).returncode, 2)
        self.assertEqual(self.run_hook("Agent", {}, env={"HARNESS_RELAUNCH_THRESHOLD": "50000",
                                                         "HARNESS_RELAUNCH_GRACE": "20000"}).returncode, 0)
        self.assertEqual(self.run_hook("Agent", {}, env={"HARNESS_RELAUNCH_THRESHOLD": "junk"}).returncode, 0)

    def test_sub_agent_is_not_this_gates_business(self):
        self.ctx(400_000)
        self.assertEqual(self.run_hook("Agent", {"prompt": "go"}, agent="a1").returncode, 0)

    def test_fail_open_cases(self):
        r = subprocess.run([sys.executable, str(HOOK)], input="garbage", capture_output=True, text=True,
                           env={**os.environ, **self.env}, timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.run_hook("Agent", {}).returncode, 0)  # no transcript file
        self.assertEqual(self.last_stat()["result"], "non-mesure")
        self.session.write_text('{"type":"user"}\n')  # no usage
        self.assertEqual(self.run_hook("Agent", {}).returncode, 0)

    def test_kill_switch(self):
        self.ctx(500_000)
        r = self.run_hook("Agent", {}, env={"HARNESS_RELAUNCH_THRESHOLD_GATE_DISABLE": "1"})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "skip-disabled")


    def test_options_before_dash_p_are_refused(self):
        self.ctx(170_000)
        for cmd in ("claude --model sonnet -p x", "claude --dangerously-skip-permissions --print x",
                    "FOO=1 bash -c 'claude --model m -p x'"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_hook("Bash", {"command": cmd}).returncode, 2)

    def test_quoted_text_is_not_a_launch(self):
        self.ctx(170_000)
        for cmd in ("printf '%s' 'a; claude -p x'", 'echo "x | claude -p y"', "echo 'a\nclaude -p x'",
                    "git commit -m 'run claude -p later'"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_hook("Bash", {"command": cmd}).returncode, 0)


if __name__ == "__main__":
    unittest.main()
