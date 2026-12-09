#!/usr/bin/env python3
"""Tests for adapters/claude-code/hooks/environ-names-gate.py. Zero network: the hook runs as a
subprocess with the JSON payload on stdin, exactly like under the real harness; gate-stats isolated
in a tempdir."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "adapters" / "claude-code" / "hooks" / "environ-names-gate.py"


def run_hook(stdin_text: str, env_extra: dict) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("HARNESS_ENVIRON_NAMES_GATE_DISABLE", None)  # isolate from the caller
    env.update(env_extra)
    return subprocess.run([sys.executable, str(HOOK)], input=stdin_text,
                          capture_output=True, text=True, env=env, timeout=30)


def bash_payload(cmd: str) -> str:
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}})


BLOCKED = [
    "tr '\\0' '\\n' < /proc/1234/environ",
    "cat /proc/self/environ",
    "xargs -0 -n1 < /proc/42/environ | sed 's/API_KEY=.*/API_KEY=x/'",   # masks one key only
    "tr '\\0' '\\n' < /proc/42/environ | tee /tmp/env.txt | cut -d= -f1",  # copy before reduction
    "strings /proc/$PID/environ > /tmp/e; echo done",
    "tr '\\0' '\\n' < /proc/42/environ | grep -o '[^=]*'",          # unanchored: value fragments
    "tr '\\0' '\\n' < /proc/42/environ | grep -o '^[^=]*=[^=]*'",   # keeps the start of the value
]
PASSED = [
    "tr '\\0' '\\n' < /proc/1234/environ | cut -d= -f1",
    "tr '\\0' '\\n' < /proc/1234/environ | sed 's/=.*//'",
    "tr '\\0' '\\n' < /proc/1234/environ | awk -F= '{print $1}'",
    "tr '\\0' '\\n' < /proc/1234/environ | grep -c '^TOKEN='",
    "ls -l /proc/1234/environ",
    "echo 'read /proc/<pid>/environ with care'",
    "ps aux | head -5",
]


class TestEnvironNamesGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stats = Path(self.tmp.name) / "stats.jsonl"
        self.env = {"HARNESS_GATE_STATS": str(self.stats)}

    def tearDown(self):
        self.tmp.cleanup()

    def last_stat(self) -> dict:
        return json.loads(self.stats.read_text(encoding="utf-8").strip().splitlines()[-1])

    def test_founding_incident_blocks_with_alternative(self):
        r = run_hook(bash_payload("tr '\\0' '\\n' < /proc/1234/environ"), self.env)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("BLOCKED (environ-names gate)", r.stderr)
        self.assertIn("cut -d= -f1", r.stderr)
        self.assertIn("HARNESS_ENVIRON_NAMES_GATE_DISABLE=1", r.stderr)
        st = self.last_stat()
        self.assertEqual(st["result"], "block")
        self.assertEqual(st["hook"], "environ-names")
        self.assertIn("/proc/1234/environ", st["cmd"])

    def test_unreduced_variants_block(self):
        for cmd in BLOCKED:
            with self.subTest(cmd=cmd):
                r = run_hook(bash_payload(cmd), self.env)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertEqual(self.last_stat()["result"], "block")

    def test_reductions_and_non_reads_pass(self):
        for cmd in PASSED:
            with self.subTest(cmd=cmd):
                r = run_hook(bash_payload(cmd), self.env)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stderr, "")
                self.assertEqual(self.last_stat()["result"], "pass")

    def test_unparsable_warns_without_blocking(self):
        r = run_hook(bash_payload("cat /proc/1/environ | cut -d= -f1 'unterminated"), self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last_stat()["result"], "warn")
        ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("cut -d= -f1", ctx)

    def test_internal_exception_is_journaled_fail_open(self):
        """tool_input as a non-empty list raises inside main(): exit 0 AND a fail-open line in the journal."""
        r = run_hook(json.dumps({"tool_name": "Bash", "tool_input": ["x"]}), self.env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "fail-open")

    def test_kill_switch(self):
        env = dict(self.env, HARNESS_ENVIRON_NAMES_GATE_DISABLE="1")
        r = run_hook(bash_payload("cat /proc/self/environ"), env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "skip-disabled")

    def test_fail_open_on_garbage(self):
        r = run_hook("not json{", self.env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "fail-open")

    def test_other_tool_is_skipped(self):
        r = run_hook(json.dumps({"tool_name": "Read", "tool_input": {"file_path": "/proc/1/environ"}}), self.env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "skip-not-bash")


if __name__ == "__main__":
    unittest.main()
