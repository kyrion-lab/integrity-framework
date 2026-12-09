#!/usr/bin/env python3
"""Tests for adapters/claude-code/hooks/irreversible-git-gate.py.

Zero network: the hook runs as a subprocess with the JSON payload on stdin,
exactly like under the real harness. Gate-stats is isolated in a tempdir, and
the disposable perimeter is pinned to one subdirectory of it (the tempdir
itself lives under /tmp, the default disposable directory)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "adapters" / "claude-code" / "hooks" / "irreversible-git-gate.py"


def run_hook(stdin_text: str, env_extra: dict) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    for leak in ("HARNESS_IRREVERSIBLE_GIT_GATE_DISABLE", "HARNESS_DISPOSABLE_DIRS",
                 "HARNESS_STATE_DIR", "HARNESS_GATE_STATS"):
        env.pop(leak, None)  # isolate from the caller's own harness
    env.update(env_extra)
    return subprocess.run([sys.executable, str(HOOK)], input=stdin_text,
                          capture_output=True, text=True, env=env, timeout=30)


class TestIrreversibleGitGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / "work" / "repo"
        self.scratch = root / "scratch"
        self.stats = root / "stats.jsonl"
        self.env = {"HARNESS_GATE_STATS": str(self.stats),
                    "HARNESS_STATE_DIR": str(root / "state"),
                    "HARNESS_DISPOSABLE_DIRS": str(self.scratch)}

    def tearDown(self):
        self.tmp.cleanup()

    def run_cmd(self, cmd: str, cwd: Path | None = None, env: dict | None = None):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd},
                              "cwd": str(cwd or self.repo)})
        return run_hook(payload, env or self.env)

    def last_stat(self) -> dict:
        lines = self.stats.read_text(encoding="utf-8").strip().splitlines()
        return json.loads(lines[-1])

    def test_nominal_git_passes(self):
        for cmd in ("git status", "git push origin main", "git push --force-with-lease origin main",
                    "git reset --soft HEAD~1", "git clean -n", "git clean -nfd",
                    "git log --oneline -3 && git diff", "git -C /x commit -m 'git reset --hard'",
                    "echo 'git push --force'", "git gc"):
            with self.subTest(cmd=cmd):
                r = self.run_cmd(cmd)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stderr, "")
                self.assertEqual(self.last_stat()["result"], "pass")

    def test_push_dry_run_cancelled_by_no_dry_run_is_refused(self):
        r = self.run_cmd("git push --dry-run --no-dry-run --force origin main")
        self.assertEqual(r.returncode, 2, r.stderr)
        r = self.run_cmd("git push --dry-run --force origin main")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_push_dry_run_passes_even_with_force(self):
        for cmd in ("git push --dry-run --force origin main", "git push -n --force origin main",
                    "git push --force --dry-run origin main", "git push -nf origin main",
                    "git push --dry-run --delete origin old"):
            with self.subTest(cmd=cmd):
                r = self.run_cmd(cmd)
                self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_cmd("git push --force origin main")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_founding_shapes_block_with_alternative(self):
        for cmd in ("git push --force origin main", "git push -f origin main", "git push -uf origin x",
                    "git push origin +main", "git push origin :old-branch", "git push --delete origin x",
                    "git push --mirror backup", "git reset --hard HEAD~3", "git clean -fd",
                    "git clean --force", "git prune", "git gc --prune=now", "git reflog expire --all",
                    "cd /x; sudo git reset --hard", "FOO=1 git -c a=b reset --hard"):
            with self.subTest(cmd=cmd):
                r = self.run_cmd(cmd)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("--force-with-lease", r.stderr)
                self.assertIn("DESTRUCTIVE-AUTHORIZED", r.stderr)
                stat = self.last_stat()
                self.assertEqual(stat["result"], "block")
                self.assertTrue(stat["pattern"].startswith("git "))

    def test_disposable_dir_exempts_local_gestures_not_push(self):
        r = self.run_cmd("git reset --hard", cwd=self.scratch / "wt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last_stat()["result"], "skip-disposable")
        r = self.run_cmd("git -C %s clean -fdx" % (self.scratch / "wt"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last_stat()["result"], "skip-disposable")
        r = self.run_cmd("git push --force origin main", cwd=self.scratch / "wt")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_authorization_tag_lets_through_and_journals(self):
        r = self.run_cmd("git reset --hard origin/main  # [DESTRUCTIVE-AUTHORIZED reason=operator asked]")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last_stat()["result"], "skip-authorized")

    def test_kill_switch(self):
        env = dict(self.env, HARNESS_IRREVERSIBLE_GIT_GATE_DISABLE="1")
        r = self.run_cmd("git push --force", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last_stat()["result"], "skip-disabled")

    def test_fail_open_and_out_of_scope(self):
        r = run_hook("not json", self.env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "fail-open")
        r = self.run_cmd("git reset --hard 'unterminated")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "fail-open")
        r = run_hook(json.dumps({"tool_name": "Write", "tool_input": {"file_path": "/x"}}), self.env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.last_stat()["result"], "skip-not-bash")


if __name__ == "__main__":
    unittest.main(verbosity=2)
