#!/usr/bin/env python3
"""Tests for adapters/claude-code/restore/restore.py (layer 20).

Real borg in a throwaway repository when `borg` is on PATH (those tests skip cleanly otherwise). Nothing is
enabled, no real timer or repository is touched: HOME-free, every path lives in a temp directory."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "adapters" / "claude-code" / "restore" / "restore.py"
HAS_BORG = shutil.which("borg") is not None
ENV = dict(os.environ, BORG_UNKNOWN_UNENCRYPTED_REPO_ACCESS_IS_OK="yes", BORG_RELOCATED_REPO_ACCESS_IS_OK="yes")
ENV.pop("RESTORE_BORG_REPO", None)


def run(*args, env=None, stdin=subprocess.DEVNULL):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                          env=env or ENV, stdin=stdin)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.src, self.repo, self.units, self.conf = t / "src", t / "repo", t / "units", t / "conf.json"
        (self.src / "sub").mkdir(parents=True)
        (self.src / "a.txt").write_text("alpha\n")
        (self.src / "sub" / "b.txt").write_text("beta\n")

    def tearDown(self):
        self.tmp.cleanup()

    def install(self, *extra, env=None):
        return run("install", "--repo", str(self.repo), "--paths", str(self.src), "--units-dir", str(self.units),
                   "--config", str(self.conf), *extra, env=env)


class TestInstall(Base):
    def test_writes_units_never_enables(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        timer = (self.units / "restore-backup.timer").read_text()
        self.assertIn("OnCalendar=*-*-* 02:00:00", timer)
        self.assertIn("backup --config %s" % self.conf, (self.units / "restore-backup.service").read_text())
        self.assertIn("systemctl --user enable --now", r.stdout)  # printed for the person, never run
        self.assertIn(str(self.repo), self.conf.read_text())
        self.assertFalse(self.repo.exists())  # no --init: the repository is not created behind your back

    def test_repo_from_environment(self):
        env = dict(ENV, RESTORE_BORG_REPO=str(self.repo))
        r = run("install", "--paths", str(self.src), "--units-dir", str(self.units), "--config", str(self.conf),
                env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(str(self.repo), self.conf.read_text())

    def test_no_repository_no_terminal_refuses_and_writes_nothing(self):
        r = run("install", "--paths", str(self.src), "--units-dir", str(self.units), "--config", str(self.conf))
        self.assertEqual(r.returncode, 2)
        self.assertIn("no repository", r.stderr)
        self.assertFalse(self.conf.exists())
        self.assertFalse(self.units.exists())

    def test_empty_answer_refuses(self):
        # a pipe is not a tty: the tool refuses instead of reading; this pins that no default is invented
        r = run("install", "--paths", str(self.src), "--units-dir", str(self.units), "--config", str(self.conf),
                stdin=subprocess.PIPE)
        self.assertEqual(r.returncode, 2)
        self.assertFalse(self.conf.exists())

    def test_verify_without_config_is_rc2(self):
        r = run("verify", "--config", str(self.conf))
        self.assertEqual(r.returncode, 2)


@unittest.skipUnless(HAS_BORG, "borg is not installed: restore round trip not measured")
class TestRoundTrip(Base):
    def setUp(self):
        super().setUp()
        r = self.install("--init", "--encryption", "none")
        self.assertEqual(r.returncode, 0, r.stderr)
        b = run("backup", "--config", str(self.conf))
        self.assertEqual(b.returncode, 0, b.stderr)

    def test_restore_matches(self):
        r = run("verify", "--config", str(self.conf))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("IDENTICAL", r.stdout)

    def test_modified_source_is_reported(self):
        (self.src / "a.txt").write_text("changed\n")
        (self.src / "new.txt").write_text("new\n")
        r = run("verify", "--config", str(self.conf))
        self.assertEqual(r.returncode, 1)
        self.assertIn("a.txt", r.stdout)
        self.assertIn("new.txt", r.stdout)

    def test_throwaway_directory_is_removed(self):
        tmpdir = Path(self.tmp.name) / "scratch"
        tmpdir.mkdir()
        run("verify", "--config", str(self.conf), env=dict(ENV, TMPDIR=str(tmpdir)))
        self.assertEqual(list(tmpdir.iterdir()), [])

    def test_empty_repository_is_rc2(self):
        shutil.rmtree(self.repo)
        subprocess.run(["borg", "init", "--encryption=none", str(self.repo)], env=ENV, capture_output=True)
        r = run("verify", "--config", str(self.conf))
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
