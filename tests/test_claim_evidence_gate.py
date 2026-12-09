#!/usr/bin/env python3
"""Tests for adapters/claude-code/hooks/claim-evidence-gate.py (Stop hook).

The hook runs as a subprocess with the Stop payload on stdin and a synthetic
transcript, gate-stats isolated in a tempdir."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "adapters" / "claude-code" / "hooks" / "claim-evidence-gate.py"


def bash_event(cmd, output="ok", is_error=False, result=True):
    """A Bash call and, unless result=False, its tool_result, as two events."""
    evs = [{"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Bash", "id": "t1", "input": {"command": cmd}}]}}]
    if result:
        evs.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": output, "is_error": is_error}]}})
    return evs


class TestClaimEvidenceGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.stats = self.root / "stats.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def run_stop(self, text, events=(), env_extra=None, **payload_extra):
        tr = self.root / "t.jsonl"
        tr.write_text("\n".join(json.dumps(e) for e in events), encoding="utf-8")
        env = dict(os.environ)
        for leak in ("HARNESS_CLAIM_EVIDENCE_GATE_DISABLE", "HARNESS_CLAIM_EVIDENCE_BLOCK",
                     "HARNESS_STATE_DIR", "HARNESS_GATE_STATS"):
            env.pop(leak, None)
        env.update({"HARNESS_GATE_STATS": str(self.stats), "HARNESS_STATE_DIR": str(self.root / "s")})
        env.update(env_extra or {})
        payload = {"transcript_path": str(tr), "last_assistant_message": text, **payload_extra}
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                              capture_output=True, text=True, env=env, timeout=30)

    def last_result(self):
        return json.loads(self.stats.read_text().splitlines()[-1])["result"]

    BLOCK = {"HARNESS_CLAIM_EVIDENCE_BLOCK": "1"}

    def test_claim_without_check_is_refused_in_block_mode(self):
        r = self.run_stop("The bug is fixed.", env_extra=self.BLOCK)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("no verification command", r.stderr)
        self.assertEqual(self.last_result(), "block")

    def test_claim_without_check_only_warns_by_default(self):
        r = self.run_stop("All tests pass.")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_result(), "warn")

    def test_warning_reaches_the_user_on_stdout_json(self):
        # Claude Code drops stderr on exit 0; systemMessage on stdout is what it shows.
        r = self.run_stop("All tests pass.")
        self.assertIn("claim-evidence-gate", json.loads(r.stdout)["systemMessage"])

    def test_claim_after_a_test_run_passes(self):
        r = self.run_stop("The bug is fixed.", bash_event("python3 -m pytest tests -q"), self.BLOCK)
        self.assertEqual((r.returncode, self.last_result()), (0, "pass-evidenced"))

    def test_command_that_only_mentions_the_verb_is_not_evidence(self):
        r = self.run_stop("The bug is fixed.", bash_event("echo pytest"), self.BLOCK)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_command_that_could_not_run_is_not_evidence(self):
        r = self.run_stop("The bug is fixed.", bash_event("pytest", "bash: pytest: Permission denied"), self.BLOCK)
        self.assertEqual(r.returncode, 2, r.stderr)
        r = self.run_stop("The bug is fixed.", bash_event("pytest", "boom", is_error=True), self.BLOCK)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_call_without_result_is_not_evidence(self):
        r = self.run_stop("The bug is fixed.", bash_event("pytest", result=False), self.BLOCK)
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_verb_after_cd_or_python_m_is_evidence(self):
        for cmd in ("cd /tmp/x && python3 -m pytest -q", "FOO=1 pytest tests", "ls | wc -l"):
            r = self.run_stop("The bug is fixed.", bash_event(cmd), self.BLOCK)
            self.assertEqual(r.returncode, 0, cmd)

    def test_unreadable_transcript_fails_open(self):
        payload = {"transcript_path": str(self.root / "nope.jsonl"), "last_assistant_message": "The bug is fixed."}
        env = dict(os.environ, HARNESS_GATE_STATS=str(self.stats), HARNESS_CLAIM_EVIDENCE_BLOCK="1")
        r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last_result(), "skip-no-transcript")

    def test_bare_fixed_is_a_claim(self):
        for t in ("Fixed", "Done and fixed\nFixed\n", "deployed"):
            r = self.run_stop(t, env_extra=self.BLOCK)
            self.assertEqual(r.returncode, 2, t)

    def test_failure_statements_are_not_claims(self):
        for t in ("No tests passed.", "0 tests passed.", "Not all tests pass.",
                  "It is still not working. No checks passed."):
            r = self.run_stop(t, env_extra=self.BLOCK)
            self.assertEqual(r.returncode, 0, t)

    def test_text_without_claim_passes(self):
        r = self.run_stop("I looked at the file and will change it next.", env_extra=self.BLOCK)
        self.assertEqual((r.returncode, self.last_result()), (0, "pass"))

    def test_claim_inside_code_or_quote_is_not_a_claim(self):
        r = self.run_stop("Run `echo fixed.` then:\n```\nall tests pass\n```\n> it is fixed", env_extra=self.BLOCK)
        self.assertEqual(r.returncode, 0)

    def test_french_claim_is_seen(self):
        r = self.run_stop("Le problème est corrigé.", env_extra=self.BLOCK)
        self.assertEqual(r.returncode, 2)

    def test_second_stop_in_a_row_never_loops(self):
        r = self.run_stop("The bug is fixed.", env_extra=self.BLOCK, stop_hook_active=True)
        self.assertEqual((r.returncode, self.last_result()), (0, "skip-stop-active"))

    def test_disarm_env(self):
        r = self.run_stop("The bug is fixed.", env_extra={**self.BLOCK, "HARNESS_CLAIM_EVIDENCE_GATE_DISABLE": "1"})
        self.assertEqual((r.returncode, self.last_result()), (0, "skip-disabled"))

    def test_garbage_payload_fails_open(self):
        env = dict(os.environ, HARNESS_GATE_STATS=str(self.stats))
        r = subprocess.run([sys.executable, str(HOOK)], input="not json", capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
