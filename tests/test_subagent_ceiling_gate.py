#!/usr/bin/env python3
"""Tests for adapters/claude-code/hooks/subagent-ceiling-gate.py.

Zero network: the hook runs as a subprocess with the JSON payload on stdin. The sub-agent transcript is a
file written in a tempdir at the path Claude Code uses (<session>/subagents/agent-<id>.jsonl)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "adapters" / "claude-code" / "hooks" / "subagent-ceiling-gate.py"


class TestSubagentCeilingGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.session = self.root / "sess.jsonl"
        self.env = {"HARNESS_GATE_STATS": str(self.root / "stats.jsonl"),
                    "HARNESS_STATE_DIR": str(self.root / "state")}

    def tearDown(self):
        self.tmp.cleanup()

    def transcript(self, agent="a1", tokens=0, extra_lines=()):
        d = self.root / "sess" / "subagents"
        d.mkdir(parents=True, exist_ok=True)
        usage = {"input_tokens": 10, "cache_read_input_tokens": tokens - 10, "cache_creation_input_tokens": 0}
        lines = [json.dumps({"type": "assistant", "message": {"usage": usage}})] + list(extra_lines)
        (d / ("agent-%s.jsonl" % agent)).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def run_hook(self, tool, tin, agent="a1", env=None):
        payload = {"tool_name": tool, "tool_input": tin, "transcript_path": str(self.session)}
        if agent:
            payload["agent_id"] = agent
        e = dict(os.environ)
        for leak in ("HARNESS_SUBAGENT_CEILING_SOFT", "HARNESS_SUBAGENT_CEILING_HARD",
                     "HARNESS_SUBAGENT_CEILING_DISABLE", "HARNESS_STATE_DIR", "HARNESS_GATE_STATS"):
            e.pop(leak, None)
        e.update(self.env)
        e.update(env or {})
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                              capture_output=True, text=True, env=e, timeout=30)

    def last_stat(self):
        return json.loads((self.root / "stats.jsonl").read_text().strip().splitlines()[-1])

    def test_below_soft_everything_passes(self):
        self.transcript(tokens=119_000)
        for tool, tin in (("Bash", {"command": "rm -rf build"}), ("Edit", {"file_path": "/x/a.py"}),
                          ("Read", {"file_path": "/x"})):
            with self.subTest(tool=tool):
                self.assertEqual(self.run_hook(tool, tin).returncode, 0)

    def test_soft_refuses_new_work_with_four_parts(self):
        self.transcript(tokens=125_000)
        for tool, tin in (("Read", {"file_path": "/x"}), ("Edit", {"file_path": "/x/a.py"}),
                          ("Bash", {"command": "pytest -q"}), ("Agent", {"prompt": "go"}),
                          ("Bash", {"command": "git commit -m x && rm -rf y"})):
            with self.subTest(tool=tool, tin=tin):
                r = self.run_hook(tool, tin)
                self.assertEqual(r.returncode, 2, r.stderr)
        r = self.run_hook("Read", {"file_path": "/x"})
        for part in ("125k", "soft ceiling 120k", "SubagentHandback", "HARNESS_SUBAGENT_CEILING_DISABLE"):
            self.assertIn(part, r.stderr)
        self.assertEqual(self.last_stat()["result"], "block-soft")

    def test_soft_lets_through_commit_report_and_handback(self):
        self.transcript(tokens=130_000)
        for tool, tin in (("Bash", {"command": "git add -A"}),
                          ("Bash", {"command": "git -C /w commit -m 'done'"}),
                          ("Bash", {"command": "git commit -m \"$(cat <<'EOF'\nmsg; more\nEOF\n)\""}),
                          ("Bash", {"command": "git status --short"}),
                          ("Write", {"file_path": "/w/report.md"}), ("Edit", {"file_path": "/w/notes.txt"}),
                          ("SubagentHandback", {"message": "account"})):
            with self.subTest(tool=tool, tin=tin):
                r = self.run_hook(tool, tin)
                self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last_stat()["result"], "pass-soft")

    def test_hard_only_handback(self):
        self.transcript(tokens=170_000)
        for tool, tin in (("Bash", {"command": "git commit -m x"}), ("Write", {"file_path": "/w/r.md"}),
                          ("Read", {"file_path": "/x"})):
            with self.subTest(tool=tool):
                r = self.run_hook(tool, tin)
                self.assertEqual(r.returncode, 2)
                self.assertIn("hard ceiling 160k", r.stderr)
        self.assertEqual(self.run_hook("SubagentHandback", {"message": "m"}).returncode, 0)

    def test_env_overrides_ceilings(self):
        self.transcript(tokens=60_000)
        env = {"HARNESS_SUBAGENT_CEILING_SOFT": "50000", "HARNESS_SUBAGENT_CEILING_HARD": "55000"}
        r = self.run_hook("Read", {"file_path": "/x"}, env=env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("hard ceiling 55k", r.stderr)
        self.assertEqual(self.run_hook("Read", {"file_path": "/x"}).returncode, 0)  # defaults: 60k is fine

    def test_hard_never_below_soft(self):
        self.transcript(tokens=100_000)
        env = {"HARNESS_SUBAGENT_CEILING_SOFT": "90000", "HARNESS_SUBAGENT_CEILING_HARD": "10"}
        r = self.run_hook("Bash", {"command": "git add -A"}, env=env)
        self.assertEqual(r.returncode, 2)
        self.assertIn("hard ceiling 90k", r.stderr)  # hard 10 is raised to soft 90k, never below it

    def test_main_session_is_never_touched(self):
        self.transcript(tokens=400_000)
        self.assertEqual(self.run_hook("Read", {"file_path": "/x"}, agent=None).returncode, 0)

    def test_last_message_counts_not_the_largest(self):
        d = self.root / "sess" / "subagents"
        d.mkdir(parents=True)
        big = {"type": "assistant", "message": {"usage": {"input_tokens": 900_000}}}
        small = {"type": "assistant", "message": {"usage": {"input_tokens": 5_000}}}
        (d / "agent-a1.jsonl").write_text(json.dumps(big) + "\n" + json.dumps(small) + "\n")
        self.assertEqual(self.run_hook("Read", {"file_path": "/x"}).returncode, 0)

    def test_fail_open_cases(self):
        for label, payload in (("garbage", "not json"), ("array", "[]")):
            with self.subTest(label):
                r = subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True,
                                   env={**os.environ, **self.env}, timeout=30)
                self.assertEqual(r.returncode, 0)
        # no transcript file at all
        self.assertEqual(self.run_hook("Read", {"file_path": "/x"}).returncode, 0)
        self.assertEqual(self.last_stat()["result"], "non-mesure")
        # transcript without any usage
        d = self.root / "sess" / "subagents"
        d.mkdir(parents=True)
        (d / "agent-a1.jsonl").write_text('{"type":"user"}\n')
        self.assertEqual(self.run_hook("Read", {"file_path": "/x"}).returncode, 0)
        # hostile agent_id never builds a path
        self.assertEqual(self.run_hook("Read", {"file_path": "/x"}, agent="../../etc").returncode, 0)

    def test_kill_switch(self):
        self.transcript(tokens=200_000)
        r = self.run_hook("Read", {"file_path": "/x"}, env={"HARNESS_SUBAGENT_CEILING_DISABLE": "1"})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "skip-disabled")


    def test_soft_git_exception_is_one_command_only(self):
        self.transcript(tokens=130_000)
        for cmd in ("git status\npytest -q", "git status\nrm -rf x", "git commit -m x $(rm -rf y)",
                    "git commit -m \"`rm -rf y`\"", "git log > out.txt"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.run_hook("Bash", {"command": cmd}).returncode, 2)
        self.assertEqual(self.run_hook("Bash", {"command": "git commit -m 'a\n\nb; c'"}).returncode, 0)

    def test_hard_refusal_has_a_way_out_without_the_tool(self):
        self.transcript(tokens=170_000)
        r = self.run_hook("Read", {"file_path": "/x"})
        self.assertIn("final reply", r.stderr)
        self.assertIn("if your host provides", r.stderr)

    def test_last_measure_is_read_not_none(self):
        d = self.root / "sess" / "subagents"
        d.mkdir(parents=True)
        small = {"type": "assistant", "message": {"usage": {"input_tokens": 5_000}}}
        big = {"type": "assistant", "message": {"usage": {"input_tokens": 170_000}}}
        (d / "agent-a1.jsonl").write_text(json.dumps(small) + "\n" + json.dumps(big) + "\n")
        r = self.run_hook("Read", {"file_path": "/x"})
        self.assertEqual(r.returncode, 2, r.stderr)  # a reader that returns None would pass (rc 0)

    def test_odd_json_line_does_not_hide_the_last_measure(self):
        big = {"type": "assistant", "message": {"usage": {"input_tokens": 170_000}}}
        self.transcript(tokens=170_000, extra_lines=['[{"usage":{}}]', '{"usage": 3}', '"usage"'])
        self.assertEqual(self.run_hook("Read", {"file_path": "/x"}).returncode, 2)


if __name__ == "__main__":
    unittest.main()
