#!/usr/bin/env python3
"""Tests for adapters/claude-code/warden/warden-install.py.

Zero firewall: the tool is only ever run in dry-run or refusal mode, with a PATH that holds a trap `nft` which
fails the test if it is called."""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WARDEN = ROOT / "adapters" / "claude-code" / "warden" / "warden-install.py"


class TestWardenInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        trap = Path(self.tmp.name) / "bin"
        trap.mkdir()
        self.log = Path(self.tmp.name) / "nft-called"
        for tool in ("nft", "iptables", "ip6tables"):
            f = trap / tool
            f.write_text("#!/bin/sh\necho %s >> %s\nexit 99\n" % (tool, self.log))
            f.chmod(f.stat().st_mode | stat.S_IEXEC)
        self.env = dict(os.environ, PATH=str(trap) + os.pathsep + os.environ.get("PATH", ""))

    def tearDown(self):
        self.tmp.cleanup()

    def run_w(self, *args):
        return subprocess.run([sys.executable, str(WARDEN), *args], capture_output=True, text=True, env=self.env, timeout=30)

    def test_dry_run_default_prints_rules_and_never_calls_nft(self):
        r = self.run_w("--allow", "140.82.112.3,185.199.108.0/22,2606:50c0::/32", "--dns", "1.1.1.1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("DRY RUN", r.stdout)
        self.assertIn("table inet warden", r.stdout)
        self.assertIn("ip daddr { 140.82.112.3/32, 185.199.108.0/22 } tcp dport { 80, 443 } accept", r.stdout)
        self.assertIn("ip6 daddr { 2606:50c0::/32 }", r.stdout)
        self.assertIn("th dport 53 accept", r.stdout)
        self.assertTrue(r.stdout.rstrip().endswith("}"))
        self.assertFalse(self.log.exists(), "nft/iptables must never run in a dry run")

    def test_refusals_never_call_nft(self):
        self.assertEqual(self.run_w().returncode, 2)  # empty list
        self.assertEqual(self.run_w("--allow", "1.2.3.4; rm -rf /").returncode, 2)  # not an address
        self.assertEqual(self.run_w("--allow", "1.2.3.4", "--ports", "0").returncode, 2)
        r = self.run_w("--allow", "1.2.3.4", "--apply")  # no --yes
        self.assertEqual(r.returncode, 2)
        self.assertIn("nothing loaded", r.stderr)
        self.assertFalse(self.log.exists())

    def test_established_rule_is_for_replies_only(self):
        r = self.run_w("--allow", "1.2.3.4")
        est = [ln for ln in r.stdout.splitlines() if "established" in ln]
        self.assertEqual(len(est), 1, r.stdout)
        self.assertIn("ct direction reply", est[0])

    def test_empty_ports_refused(self):
        for ports in ("", ",", " "):
            r = self.run_w("--allow", "1.2.3.4", "--ports=" + ports)
            self.assertEqual(r.returncode, 2, r.stdout)
            self.assertNotIn("dport {  }", r.stdout)
        self.assertFalse(self.log.exists())

    def test_allow_file(self):
        f = Path(self.tmp.name) / "allow.txt"
        f.write_text("# partners\n10.0.0.0/8  # lan\n\n203.0.113.9\n")
        r = self.run_w("--allow-file", str(f))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("10.0.0.0/8, 203.0.113.9/32", r.stdout)


if __name__ == "__main__":
    unittest.main()
