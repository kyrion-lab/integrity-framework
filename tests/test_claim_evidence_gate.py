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


def bash_event(cmd):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Bash", "id": "t1", "input": {"command": cmd}}]}}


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
        self.assertIn("claim-evidence-gate", r.stderr)
        self.assertEqual(self.last_result(), "warn")

    def test_claim_after_a_test_run_passes(self):
        r = self.run_stop("The bug is fixed.", [bash_event("python3 -m pytest tests -q")], self.BLOCK)
        self.assertEqual((r.returncode, self.last_result()), (0, "pass-evidenced"))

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
