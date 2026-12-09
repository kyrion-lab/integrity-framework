#!/usr/bin/env python3
"""Tests for adapters/claude-code/hooks/approval-gate.py and approval-stamp.py.

No hardware key: approvals are signed with a throwaway software ed25519 key made in a tempdir."""
from __future__ import annotations

import hashlib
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

    def approve(self):
        """File the request for RISKY, sign it, return the path of the granted record."""
        self.assertEqual(self.gate(RISKY).returncode, 2)
        r = self.stamp("approve", self.request_id())
        self.assertEqual(r.returncode, 0, r.stderr)
        return next((self.dir / "granted").glob("*.json"))

    def sign_record(self, expires, key=None):
        """Write a granted record for RISKY signed by `key` for the given expiry (no gate involved)."""
        sha = hashlib.sha256(RISKY.encode()).hexdigest()
        msg = ("harness-approval sha256=%s expires=%d\n" % (sha, expires)).encode()
        res = subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key or self.key), "-n", "harness-approval"],
                             input=msg, capture_output=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        (self.dir / "granted").mkdir(exist_ok=True)
        f = self.dir / "granted" / (sha + ".json")
        f.write_text(json.dumps({"sha256": sha, "expires": expires, "signature": res.stdout.decode()}))
        return f

    def test_harmless_passes(self):
        # the gate is live: the same shell line with a risky command is refused, so the pass is not blind
        self.assertEqual(self.gate("ls -la && git status").returncode, 0)
        self.assertEqual(self.gate("ls -la && " + RISKY).returncode, 2)

    def test_quoted_text_passes(self):
        self.assertEqual(self.gate("echo 'terraform apply'").returncode, 0)
        self.assertEqual(self.gate(RISKY).returncode, 2)

    def test_bash_control_words_do_not_hide_a_risky_command(self):
        for cmd in ("if terraform apply -auto-approve; then echo ok; fi",
                    "while terraform apply -auto-approve; do sleep 1; done",
                    "! terraform apply -auto-approve",
                    "{ terraform apply -auto-approve; }",
                    "(terraform apply -auto-approve)",
                    "true && if true; then kubectl delete pod web; fi"):
            self.assertEqual(self.gate(cmd).returncode, 2, cmd)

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
        self.approve()
        self.assertEqual(self.gate("terraform apply -auto-approve -target=x").returncode, 2)

    def test_approval_covers_the_exact_text_not_a_trimmed_one(self):
        self.approve()
        self.assertEqual(self.gate(RISKY + " ").returncode, 2)
        self.assertEqual(self.gate(RISKY).returncode, 0)

    def test_expired_approval_refused(self):
        # validly signed, already expired: only the deadline check can refuse it
        self.sign_record(int(time.time()) - 5)
        self.assertEqual(self.gate(RISKY).returncode, 2)
        # control: the same construction with a future deadline is accepted
        self.sign_record(int(time.time()) + 300)
        self.assertEqual(self.gate(RISKY).returncode, 0)

    def test_lifetime_above_ceiling_refused(self):
        self.sign_record(int(time.time()) + 7200)
        self.assertEqual(self.gate(RISKY).returncode, 2)

    def test_ttl_is_capped_at_signing(self):
        f = self.approve()
        f.unlink()
        self.gate(RISKY)
        r = self.stamp("approve", self.request_id(), extra={"HARNESS_APPROVAL_TTL": "99999"})
        self.assertEqual(r.returncode, 0, r.stderr)
        f = next((self.dir / "granted").glob("*.json"))
        self.assertLessEqual(json.loads(f.read_text())["expires"], int(time.time()) + 601)

    def test_replayed_record_refused(self):
        f = self.approve()
        saved = f.read_bytes()
        self.assertEqual(self.gate(RISKY).returncode, 0)
        f.write_bytes(saved)  # put the consumed record back, still signed and unexpired
        self.assertEqual(self.gate(RISKY).returncode, 2)

    def test_changed_record_is_not_consumed_as_verified(self):
        # unit level: the file is swapped while ssh-keygen runs; the new record must not ride the old check
        gate = self.load_gate()
        f = self.approve()
        newer = json.dumps({"sha256": json.loads(f.read_text())["sha256"], "expires": int(time.time()) + 100,
                            "signature": "other"})
        real = gate.subprocess.run

        def swapping(*a, **k):
            res = real(*a, **k)
            f.write_text(newer)
            return res
        gate.subprocess.run = swapping
        try:
            os.environ["HARNESS_APPROVAL_DIR"] = str(self.dir)
            os.environ["HARNESS_APPROVAL_SIGNERS"] = str(self.dir / "allowed_signers")
            self.assertFalse(gate.valid_approval(hashlib.sha256(RISKY.encode()).hexdigest()))
        finally:
            gate.subprocess.run = real
            os.environ.pop("HARNESS_APPROVAL_DIR", None)
            os.environ.pop("HARNESS_APPROVAL_SIGNERS", None)

    def test_deadline_rechecked_after_verification(self):
        gate = self.load_gate()
        f = self.approve()
        real_time = gate.time.time
        calls = {"n": 0}

        def clock():
            calls["n"] += 1
            return real_time() + (0 if calls["n"] <= 1 else 1000)  # time jumps once the check is done
        gate.time.time = clock
        try:
            os.environ["HARNESS_APPROVAL_DIR"] = str(self.dir)
            os.environ["HARNESS_APPROVAL_SIGNERS"] = str(self.dir / "allowed_signers")
            self.assertFalse(gate.valid_approval(hashlib.sha256(RISKY.encode()).hexdigest()))
        finally:
            gate.time.time = real_time
            os.environ.pop("HARNESS_APPROVAL_DIR", None)
            os.environ.pop("HARNESS_APPROVAL_SIGNERS", None)

    def load_gate(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("approval_gate_mod", str(GATE))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_forged_signature_refused(self):
        self.gate(RISKY)
        rid = self.request_id()
        r = self.stamp("approve", rid, extra={"HARNESS_APPROVAL_SIGNING_KEY": str(self.other)})
        self.assertEqual(r.returncode, 0, r.stderr)  # the signature exists: the refusal below is about the key
        self.assertTrue(list((self.dir / "granted").glob("*.json")))
        self.assertEqual(self.gate(RISKY).returncode, 2)  # signed by a key not in allowed_signers

    def test_tampered_expiry_refused(self):
        f = self.approve()
        rec = json.loads(f.read_text())
        rec["expires"] += 60
        f.write_text(json.dumps(rec))
        self.assertEqual(self.gate(RISKY).returncode, 2)  # expiry is inside the signed message

    def test_retyping_wrong_id_does_not_approve(self):
        self.gate(RISKY)
        r = subprocess.run([sys.executable, str(STAMP), "approve", self.request_id()], input="nope\n",
                           capture_output=True, text=True, env=self.env_for({"HARNESS_APPROVAL_YES": "0"}))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.gate(RISKY).returncode, 2)

    def test_kill_switch_and_bad_payload(self):
        self.assertEqual(self.gate(RISKY).returncode, 2)  # control: armed, it refuses
        self.assertEqual(self.gate(RISKY, {"HARNESS_APPROVAL_GATE_DISABLE": "1"}).returncode, 0)
        r = subprocess.run([sys.executable, str(GATE)], input="not json", capture_output=True, text=True,
                           env=self.env_for())
        self.assertEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
