#!/usr/bin/env python3
"""Tests for adapters/claude-code/restore/restore.py (layer 20).

Real borg in a throwaway repository: without `borg` on PATH the suite FAILS (a skip would let the layer
pass with no round trip ever run). Nothing is
enabled, no real timer or repository is touched: HOME-free, every path lives in a temp directory."""
from __future__ import annotations

import os
import pty
import shlex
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


def run(*args, env=None, stdin=subprocess.DEVNULL, cwd=None):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                          env=env or ENV, stdin=stdin, cwd=cwd)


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
        self.assertIn('backup --config "%s"' % self.conf, (self.units / "restore-backup.service").read_text())
        self.assertIn("systemctl --user enable --now", r.stdout)  # printed for the person, never run
        self.assertIn(str(self.repo), self.conf.read_text())
        self.assertFalse(self.repo.exists())  # no --init: the repository is not created behind your back

    def test_install_never_calls_systemctl(self):
        fake = Path(self.tmp.name) / "fakebin"
        fake.mkdir()
        log = Path(self.tmp.name) / "systemctl.log"
        (fake / "systemctl").write_text('#!/bin/sh\necho "$@" >> "%s"\nexit 0\n' % log)
        (fake / "systemctl").chmod(0o755)
        env = dict(ENV, PATH=str(fake) + os.pathsep + ENV["PATH"])
        self.assertEqual(shutil.which("systemctl", path=env["PATH"]), str(fake / "systemctl"))
        r = self.install(env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(log.exists(), "install called systemctl: " + (log.read_text() if log.exists() else ""))

    def test_units_survive_spaces_in_paths(self):
        conf = Path(self.tmp.name) / "my conf" / "restore.json"
        r = run("install", "--repo", str(self.repo), "--paths", str(self.src), "--units-dir", str(self.units),
                "--config", str(conf))
        self.assertEqual(r.returncode, 0, r.stderr)
        line = [ln for ln in (self.units / "restore-backup.service").read_text().splitlines()
                if ln.startswith("ExecStart=")][0]
        words = shlex.split(line[len("ExecStart="):])
        self.assertEqual(words[-2:], ["--config", str(conf)])
        self.assertEqual(len(words), 5)

    def test_config_in_current_directory(self):
        r = run("install", "--repo", str(self.repo), "--paths", str(self.src), "--units-dir", str(self.units),
                "--config", "restore.json", cwd=self.tmp.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((Path(self.tmp.name) / "restore.json").is_file())

    def test_tilde_in_paths_is_expanded_by_the_tool(self):
        env = dict(ENV, HOME=str(self.tmp.name))
        r = run("install", "--repo", str(self.repo), "--paths", "~/src", "--units-dir", str(self.units),
                "--config", str(self.conf), env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(str(self.src), self.conf.read_text())

    def test_docs_quote_the_tilde_paths(self):
        for f in (ROOT / "docs" / "restore.md", TOOL):
            self.assertNotIn("--paths ~", f.read_text(), f.name)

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

    def _on_pty(self, answer):
        """Run `install` with no repository and a real pseudo-terminal as stdin, typing `answer`."""
        master, slave = pty.openpty()
        try:
            os.write(master, answer)
            r = run("install", "--paths", str(self.src), "--units-dir", str(self.units), "--config", str(self.conf),
                    stdin=slave)
        finally:
            os.close(master)
            os.close(slave)
        return r

    def test_empty_answer_at_a_terminal_refuses(self):
        r = self._on_pty(b"\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no repository chosen", r.stderr)  # the question was reached: not the isatty() refusal
        self.assertNotIn("no repository: pass", r.stderr)
        self.assertFalse(self.conf.exists())
        self.assertFalse(self.units.exists())

    def test_typed_answer_at_a_terminal_is_used(self):
        r = self._on_pty(str(self.repo).encode() + b"\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(str(self.repo), self.conf.read_text())

    def test_pipe_is_not_a_terminal(self):
        r = run("install", "--paths", str(self.src), "--units-dir", str(self.units), "--config", str(self.conf),
                stdin=subprocess.PIPE)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no repository: pass", r.stderr)
        self.assertFalse(self.conf.exists())

    def test_verify_without_config_is_rc2(self):
        r = run("verify", "--config", str(self.conf))
        self.assertEqual(r.returncode, 2)


class TestBorgPresent(unittest.TestCase):
    def test_borg_is_installed(self):
        self.assertTrue(HAS_BORG, "borg is not on PATH: the restore round trip was not run, so this layer "
                                  "is not proven here")


@unittest.skipUnless(HAS_BORG, "reported as a failure by TestBorgPresent")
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
        r = run("verify", "--config", str(self.conf), env=dict(ENV, TMPDIR=str(tmpdir)))
        # rc 0 means borg extracted into a directory made under TMPDIR, so the emptiness below is a real clean-up
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("IDENTICAL", r.stdout)
        self.assertEqual(list(tmpdir.iterdir()), [])

    def test_missing_source_is_not_identical(self):
        shutil.rmtree(self.src)
        r = run("verify", "--config", str(self.conf))
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("IDENTICAL", r.stdout)

    def test_relative_repository_works_from_another_directory(self):
        base = Path(self.tmp.name)
        conf = base / "rel.json"
        r = run("install", "--repo", "copies", "--paths", str(self.src), "--units-dir", str(self.units),
                "--config", str(conf), "--init", "--encryption", "none", cwd=base)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((base / "copies").is_dir())
        elsewhere = base / "elsewhere"
        elsewhere.mkdir()
        for cmd in ("backup", "verify"):
            x = run(cmd, "--config", str(conf), cwd=elsewhere)
            self.assertEqual(x.returncode, 0, cmd + ": " + x.stdout + x.stderr)
        self.assertIn("IDENTICAL", x.stdout)

    def test_empty_repository_is_rc2(self):
        shutil.rmtree(self.repo)
        i = subprocess.run(["borg", "init", "--encryption=none", str(self.repo)], env=ENV, capture_output=True,
                           text=True)
        self.assertEqual(i.returncode, 0, i.stderr)
        r = run("verify", "--config", str(self.conf))
        self.assertEqual(r.returncode, 2)
        self.assertIn("no archive to restore", r.stderr)


if __name__ == "__main__":
    unittest.main()
