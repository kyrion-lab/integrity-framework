#!/usr/bin/env python3
"""Tests for adapters/claude-code/hooks/approval-gate.py and approval-stamp.py.

No hardware key: approvals are signed with a throwaway software ed25519 key made in a tempdir."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "adapters" / "claude-code" / "hooks"
GATE = HOOKS / "approval-gate.py"
STAMP = HOOKS / "approval-stamp.py"
RISKY = "terraform apply -auto-approve"


class TestApprovalGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.dir = root / "approval"
        self.dir.mkdir()
        self.key = root / "key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)], check=True)
        self.other = root / "other"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.other)], check=True)
        (self.dir / "allowed_signers").write_text("approver " + self.key.with_suffix(".pub").read_text())
        self.env = {"HARNESS_APPROVAL_DIR": str(self.dir), "HARNESS_STATE_DIR": str(root / "state"),
                    "HARNESS_GATE_STATS": str(root / "stats.jsonl"), "HARNESS_APPROVAL_SIGNING_KEY": str(self.key),
                    "HARNESS_APPROVAL_YES": "1"}

    def tearDown(self):
        self.tmp.cleanup()

    def env_for(self, extra=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("HARNESS_")}
        env.update(self.env)
        env.update(extra or {})
        return env

    def gate(self, cmd, extra=None):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": "/tmp"})
        return subprocess.run([sys.executable, str(GATE)], input=payload, capture_output=True, text=True,
                              env=self.env_for(extra), timeout=30)

    def stamp(self, *args, extra=None):
        return subprocess.run([sys.executable, str(STAMP), *args], capture_output=True, text=True,
                              env=self.env_for(extra), timeout=60)

    def request_id(self):
        return self.stamp("list").stdout.split()[0]

    def test_harmless_passes(self):
        self.assertEqual(self.gate("ls -la && git status").returncode, 0)

    def test_quoted_text_passes(self):
        self.assertEqual(self.gate("echo 'terraform apply'").returncode, 0)

    def test_risky_refused_with_four_parts(self):
        r = self.gate(RISKY)
        self.assertEqual(r.returncode, 2)
        for part in ("BLOCKED", "WHY", "READ BACK", "kill-switch"):
            self.assertIn(part, r.stderr)

    def test_prefixed_risky_refused(self):
        self.assertEqual(self.gate("sudo AWS_X=1 kubectl delete pod web").returncode, 2)

    def test_custom_pattern(self):
        self.assertEqual(self.gate("make release").returncode, 0)
        self.assertEqual(self.gate("make release", {"HARNESS_APPROVAL_PATTERNS": "make\\s+release"}).returncode, 2)

    def test_pending_then_panel_lists_it(self):
        self.gate(RISKY)
        self.assertIn("terraform", self.stamp("list").stdout)
        self.assertIn(RISKY, self.stamp("readback", self.request_id()).stdout)

    def test_signed_approval_lets_through_once(self):
        self.gate(RISKY)
        self.assertEqual(self.stamp("approve", self.request_id()).returncode, 0)
        self.assertEqual(self.gate(RISKY).returncode, 0)
        self.assertEqual(self.gate(RISKY).returncode, 2)  # single use

    def test_approval_does_not_cover_another_command(self):
        self.gate(RISKY)
        self.stamp("approve", self.request_id())
        self.assertEqual(self.gate("terraform apply -auto-approve -target=x").returncode, 2)

    def test_expired_approval_refused(self):
        self.gate(RISKY)
        self.stamp("approve", self.request_id())
        f = next((self.dir / "granted").glob("*.json"))
        rec = json.loads(f.read_text())
        rec["expires"] = int(time.time()) - 5
        f.write_text(json.dumps(rec))
        self.assertEqual(self.gate(RISKY).returncode, 2)

    def test_forged_signature_refused(self):
        self.gate(RISKY)
        rid = self.request_id()
        self.stamp("approve", rid, extra={"HARNESS_APPROVAL_SIGNING_KEY": str(self.other)})
        self.assertEqual(self.gate(RISKY).returncode, 2)  # signed by a key not in allowed_signers

    def test_tampered_expiry_refused(self):
        self.gate(RISKY)
        self.stamp("approve", self.request_id())
        f = next((self.dir / "granted").glob("*.json"))
        rec = json.loads(f.read_text())
        rec["expires"] += 3600
        f.write_text(json.dumps(rec))
        self.assertEqual(self.gate(RISKY).returncode, 2)

    def test_retyping_wrong_id_does_not_approve(self):
        self.gate(RISKY)
        r = subprocess.run([sys.executable, str(STAMP), "approve", self.request_id()], input="nope\n",
                           capture_output=True, text=True, env=self.env_for({"HARNESS_APPROVAL_YES": "0"}))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.gate(RISKY).returncode, 2)

    def test_kill_switch_and_bad_payload(self):
        self.assertEqual(self.gate(RISKY, {"HARNESS_APPROVAL_GATE_DISABLE": "1"}).returncode, 0)
        r = subprocess.run([sys.executable, str(GATE)], input="not json", capture_output=True, text=True,
                           env=self.env_for())
        self.assertEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
