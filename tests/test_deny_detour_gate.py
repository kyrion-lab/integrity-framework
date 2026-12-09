#!/usr/bin/env python3
"""Tests for adapters/claude-code/hooks/deny-detour-gate.py.

Zero network: the hook runs as a subprocess with the JSON payload on stdin.
Gate-stats and the settings file holding the deny rules live in a tempdir;
the real settings files are never read (HARNESS_DENY_SETTINGS pins them)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "adapters" / "claude-code" / "hooks" / "deny-detour-gate.py"


def run_hook(stdin_text: str, env_extra: dict) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    for leak in ("HARNESS_DENY_DETOUR_GATE_DISABLE", "HARNESS_DENY_SETTINGS",
                 "HARNESS_STATE_DIR", "HARNESS_GATE_STATS"):
        env.pop(leak, None)
    env.update(env_extra)
    return subprocess.run([sys.executable, str(HOOK)], input=stdin_text,
                          capture_output=True, text=True, env=env, timeout=30)


class TestDenyDetourGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = self.root / "settings.json"
        self.settings.write_text(json.dumps({"permissions": {"deny": [
            "Read(%s/vault/**)" % self.root,
            "Edit(drafts/*.md)",
            "Bash(cat %s/notes/secrets-index.md)" % self.root,
        ]}}), encoding="utf-8")
        self.stats = self.root / "stats.jsonl"
        self.env = {"HARNESS_GATE_STATS": str(self.stats),
                    "HARNESS_STATE_DIR": str(self.root / "state"),
                    "HARNESS_DENY_SETTINGS": str(self.settings)}

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, tool: str, ti: dict, env: dict | None = None):
        return run_hook(json.dumps({"tool_name": tool, "tool_input": ti, "cwd": str(self.root)}),
                        env or self.env)

    def last_stat(self) -> dict:
        return json.loads(self.stats.read_text(encoding="utf-8").strip().splitlines()[-1])

    def test_nominal_passes(self):
        for tool, ti in (("Bash", {"command": "cp src/a.py /tmp/a.py"}),
                         ("Bash", {"command": "cp /tmp/x %s/vault/x" % self.root}),
                         ("Bash", {"command": "echo 'cp %s/vault/k /tmp/k'" % self.root}),
                         ("Write", {"file_path": str(self.root / "notes" / "other.md")}),
                         ("Edit", {"file_path": str(self.root / "drafts-old" / "a.md")})):
            with self.subTest(tool=tool, ti=ti):
                r = self.call(tool, ti)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stderr, "")
                self.assertEqual(self.last_stat()["result"], "pass")

    def test_copy_of_a_read_denied_source_blocks(self):
        for cmd in ("cp %s/vault/key.txt /tmp/k" % self.root,
                    "sudo mv %s/vault/deep/a /tmp/a" % self.root,
                    "rsync -a drafts/plan.md /tmp/",
                    "cd /x && diff %s/vault/a %s/b" % (self.root, self.root)):
            with self.subTest(cmd=cmd):
                r = self.call("Bash", {"command": cmd})
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("lift the deny", r.stderr)
                stat = self.last_stat()
                self.assertEqual(stat["result"], "block")
                self.assertIn("denied by permissions.deny", stat["why"])

    def test_edit_of_a_bash_denied_path_blocks(self):
        r = self.call("Edit", {"file_path": str(self.root / "notes" / "secrets-index.md")})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("Bash deny", r.stderr)
        self.assertEqual(self.last_stat()["result"], "block")

    def test_parent_directory_copy_only_warns(self):
        r = self.call("Bash", {"command": "cp -r %s /tmp/all" % self.root})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("WARNING", r.stderr)
        self.assertEqual(self.last_stat()["result"], "warn")

    def test_no_deny_block_is_journaled(self):
        self.settings.write_text("{}", encoding="utf-8")
        r = self.call("Bash", {"command": "cp %s/vault/k /tmp/k" % self.root})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last_stat()["result"], "skip-no-deny")

    def test_kill_switch_fail_open_out_of_scope(self):
        r = self.call("Bash", {"command": "cp %s/vault/k /tmp/k" % self.root},
                      env=dict(self.env, HARNESS_DENY_DETOUR_GATE_DISABLE="1"))
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "skip-disabled")
        r = run_hook("{{{", self.env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "fail-open")
        r = self.call("Read", {"file_path": str(self.root / "vault" / "k")})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "skip-out-of-scope")


if __name__ == "__main__":
    unittest.main(verbosity=2)
