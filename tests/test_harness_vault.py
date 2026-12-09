#!/usr/bin/env python3
"""Tests for adapters/claude-code/vault/harness-vault.

Zero network. Throwaway age keys live in a temp directory; the whole file is skipped when `age` is absent
(see docs/vault.md, Known limits). No YubiKey is ever called."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from shutil import which

VAULT = Path(__file__).resolve().parent.parent / "adapters" / "claude-code" / "vault" / "harness-vault"
HAVE_AGE = bool(which("age") and which("age-keygen"))


@unittest.skipUnless(HAVE_AGE, "age / age-keygen not installed: vault tests skipped")
class TestVault(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "vault"
        self.env = dict(os.environ, HARNESS_VAULT_DIR=str(self.dir))
        self.env.pop("HARNESS_VAULT_IDENTITY", None)

    def tearDown(self):
        self.tmp.cleanup()

    def vault(self, *args, stdin=None):
        return subprocess.run([sys.executable, str(VAULT), *args], input=stdin, capture_output=True, text=True,
                              env=self.env, timeout=60)

    def test_round_trip_and_nothing_in_clear(self):
        self.assertEqual(self.vault("init").returncode, 0)
        self.assertEqual(oct((self.dir / "identity.txt").stat().st_mode & 0o777), "0o600")
        self.assertEqual(self.vault("set", "MY_API_KEY", stdin="s3cr3t-value\n").returncode, 0)
        blob = (self.dir / "secrets" / "MY_API_KEY.age").read_bytes()
        self.assertNotIn(b"s3cr3t-value", blob)
        self.assertEqual(self.vault("list").stdout.split(), ["MY_API_KEY"])
        r = self.vault("run", "MY_API_KEY", "--", sys.executable, "-c", "import os;print(os.environ['MY_API_KEY'])")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "s3cr3t-value"))
        self.assertEqual(self.vault("rm", "MY_API_KEY").returncode, 0)
        self.assertEqual(self.vault("list").stdout.split(), [])

    def test_value_nowhere_in_clear(self):
        self.vault("init")
        self.vault("set", "TOK", stdin="plain-needle-123")
        self.assertNotIn("TOK", os.environ)
        for base, _dirs, files in os.walk(self.dir):
            for name in files:
                if name != "identity.txt":
                    self.assertNotIn(b"plain-needle-123", (Path(base) / name).read_bytes())

    def test_refusals(self):
        self.assertEqual(self.vault("set", "A", stdin="x").returncode, 2)          # no vault yet
        self.vault("init")
        self.assertEqual(self.vault("init").returncode, 2)                          # already there
        self.assertEqual(self.vault("set", "bad name", stdin="x").returncode, 2)
        self.assertEqual(self.vault("set", "A", stdin="").returncode, 2)            # empty value
        self.assertEqual(self.vault("run", "NOPE", "--", "true").returncode, 1)     # unknown secret
        self.assertEqual(self.vault("run", "NOPE", "true").returncode, 2)           # no separator
        self.assertEqual(self.vault("get", "A").returncode, 2)                      # there is no get

    def test_wrong_identity_cannot_decrypt(self):
        self.vault("init")
        self.vault("set", "TOK", stdin="v")
        other = Path(self.tmp.name) / "other.txt"
        subprocess.run(["age-keygen", "-o", str(other)], capture_output=True, check=True)
        self.env["HARNESS_VAULT_IDENTITY"] = str(other)
        self.assertEqual(self.vault("run", "TOK", "--", "true").returncode, 1)

    def test_init_with_an_existing_recipient(self):
        key = Path(self.tmp.name) / "k.txt"
        out = subprocess.run(["age-keygen", "-o", str(key)], capture_output=True, text=True, check=True)
        recipient = (out.stderr + out.stdout).split("ublic key:")[-1].split()[0]
        self.assertEqual(self.vault("init", "--recipient", recipient).returncode, 0)
        self.assertFalse((self.dir / "identity.txt").exists())
        self.env["HARNESS_VAULT_IDENTITY"] = str(key)
        self.vault("set", "TOK", stdin="hello")
        r = self.vault("run", "TOK", "--", sys.executable, "-c", "import os;print(os.environ['TOK'])")
        self.assertEqual(r.stdout.strip(), "hello")


if __name__ == "__main__":
    unittest.main()
