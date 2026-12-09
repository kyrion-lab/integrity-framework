#!/usr/bin/env python3
"""Tests for adapters/claude-code/hooks/secret-plaintext-gate.py (the vault tool has its own file).

Zero network: the hook runs as a subprocess with the JSON payload on stdin, like under the real harness.
Fake keys are built by concatenation so this file holds no key-shaped literal."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "adapters" / "claude-code" / "hooks" / "secret-plaintext-gate.py"
FAKE_ANT = "sk-" + "ant-" + "A1b2C3d4E5f6G7h8I9j0K1l2"
FAKE_AKIA = "AKIA" + "ABCDEFGHIJKLMNOP"
SED_NAMES = "sed 's/=.\x2a//' .env"      # keeps only the names


class TestGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.stats = root / "gate-stats.out"
        self.env = dict(os.environ, HARNESS_GATE_STATS=str(self.stats), HARNESS_STATE_DIR=str(root / "st"))
        self.env.pop("HARNESS_SECRET_PLAINTEXT_GATE_DISABLE", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_payload(self, payload, env=None):
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True,
                              text=True, env=env or self.env, timeout=30)

    def bash(self, cmd, env=None):
        return self.run_payload({"tool_name": "Bash", "tool_input": {"command": cmd}}, env)

    def write(self, path, text):
        return self.run_payload({"tool_name": "Write", "tool_input": {"file_path": path, "content": text}})

    def assertBlocks(self, r):
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("BLOCKED (secret-plaintext gate)", r.stderr)
        for part in ("WHY:", "Do this instead:", "SECRET-AUTHORIZED", "HARNESS_SECRET_PLAINTEXT_GATE_DISABLE"):
            self.assertIn(part, r.stderr)

    def assertPasses(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")

    # --- Bash: reads
    def test_cat_env_blocks(self):
        self.assertBlocks(self.bash("cat .env"))
        self.assertBlocks(self.bash("cat /srv/app/.env.production"))
        self.assertBlocks(self.bash("grep API .env"))
        self.assertBlocks(self.bash("tail -n 3 < .env"))
        self.assertBlocks(self.bash("cd app && cat ~/.aws/credentials"))

    def test_reads_that_pass(self):
        self.assertPasses(self.bash("cat .env.example"))
        self.assertPasses(self.bash("cut -d= -f1 .env"))
        self.assertPasses(self.bash(SED_NAMES))
        self.assertPasses(self.bash("grep -c KEY .env"))
        self.assertPasses(self.bash("grep -q KEY .env"))
        self.assertPasses(self.bash("cat .env | wc -l"))
        self.assertPasses(self.bash("ls -l .env"))
        self.assertPasses(self.bash("cat README.md"))
        self.assertPasses(self.bash("echo 'cat .env' is the wrong move"))

    # --- Bash: echo and environment
    def test_echo_secret_variable_blocks(self):
        self.assertBlocks(self.bash('echo "$ANTHROPIC_API_KEY"'))
        self.assertBlocks(self.bash("printf '%s' ${GITHUB_TOKEN}"))
        self.assertBlocks(self.bash("echo key=$DB_PASSWORD"))

    def test_echo_that_passes(self):
        self.assertPasses(self.bash("echo $HOME"))
        self.assertPasses(self.bash('echo "${ANTHROPIC_API_KEY:+set}"'))
        self.assertPasses(self.bash('[ -n "$ANTHROPIC_API_KEY" ] && echo present'))
        self.assertPasses(self.bash('curl -s -H "x-api-key: $ANTHROPIC_API_KEY" https://example.invalid/ -o /dev/null'))

    def test_environment_dump_blocks(self):
        self.assertBlocks(self.bash("env"))
        self.assertBlocks(self.bash("printenv | sort"))
        self.assertBlocks(self.bash("export -p"))
        self.assertBlocks(self.bash("printenv OPENAI_API_KEY"))

    def test_environment_reduced_passes(self):
        self.assertPasses(self.bash("env | cut -d= -f1"))
        self.assertPasses(self.bash("env | wc -l"))
        self.assertPasses(self.bash("env FOO=1 true"))
        self.assertPasses(self.bash("printenv HOME"))

    # --- Bash: writes
    def test_literal_key_into_env_file_blocks(self):
        self.assertBlocks(self.bash("echo 'ANTHROPIC_API_KEY=%s' >> .env" % FAKE_ANT))
        self.assertBlocks(self.bash("echo 'TOKEN=abcdefghijklmnop1234' | tee -a .env"))

    def test_env_write_without_a_literal_passes(self):
        self.assertPasses(self.bash("echo 'DEBUG=1' >> .env"))
        self.assertPasses(self.bash("cp .env.example .env"))

    # --- Bash: vault, authorisation, switch
    def test_vault_run_passes(self):
        self.assertPasses(self.bash("harness-vault run ANTHROPIC_API_KEY -- claude -p hi"))

    def test_authorised_tag_and_kill_switch(self):
        self.assertPasses(self.bash("cat .env [SECRET-AUTHORIZED reason=rotating the key by hand]"))
        self.assertBlocks(self.bash("cat .env [SECRET-AUTHORIZED reason=]"))
        self.assertPasses(self.bash("cat .env", dict(self.env, HARNESS_SECRET_PLAINTEXT_GATE_DISABLE="1")))

    # --- defects found by review
    def test_reducer_scoped_to_its_own_pipeline(self):
        # a reducer-looking text in an independent command must not disarm the read before it
        self.assertBlocks(self.bash("cat .env; echo 'cut -d= -f1'"))
        self.assertBlocks(self.bash("cat .env && echo \"x | wc -l\""))
        self.assertBlocks(self.bash("env; echo 'sed s/=.\x2a//'"))
        self.assertPasses(self.bash("cat .env | cut -d= -f1; echo done"))
        self.assertPasses(self.bash("cat .env | wc -l && echo done"))

    def test_expansions_that_print_the_value_block(self):
        for cmd in ('echo "${DB_PASSWORD:-}"', 'echo "${DB_PASSWORD:-x}"', 'echo ${API_KEY:0:8}',
                    'echo "${GITHUB_TOKEN%x}"', 'echo "${API_KEY^^}"', "printf '%s' \"${MY_SECRET/a/b}\""):
            self.assertBlocks(self.bash(cmd))
        self.assertPasses(self.bash('echo "${DB_PASSWORD:+set}"'))
        self.assertPasses(self.bash('echo "${#DB_PASSWORD}"'))

    def test_lowercase_variable_names_block(self):
        self.assertBlocks(self.bash("printf '%s' $api_key"))
        self.assertBlocks(self.bash('echo "${db_password}"'))
        self.assertBlocks(self.bash("printenv github_token"))
        self.assertPasses(self.bash("echo $home"))

    def test_configured_identity_path_is_secret(self):
        ident = "/srv/keys/yubikey-identity.txt"
        env = dict(self.env, HARNESS_VAULT_IDENTITY="/srv/keys/vault.key")
        self.assertPasses(self.bash("cat /srv/keys/vault.key"))                  # no env: an ordinary file
        self.assertBlocks(self.bash("cat /srv/keys/vault.key", env))
        self.assertBlocks(self.bash("cat /home/u/.config/harness-vault/" + "yubikey-identity.txt"))
        self.assertBlocks(self.run_payload({"tool_name": "Read", "tool_input": {"file_path": "/srv/keys/vault.key"}}, env))
        self.assertBlocks(self.bash("cat /tmp/v/identity.txt", dict(self.env, HARNESS_VAULT_DIR="/tmp/v")))
        self.assertPasses(self.bash("cat " + ident))                             # not under a harness-vault path

    def test_authorisation_tag_is_documented_as_unauthenticated(self):
        text = (Path(__file__).resolve().parent.parent / "docs" / "vault.md").read_text()
        self.assertIn("not a proof of human origin", text)
        self.assertNotIn("Escape hatch for the human", text)

    # --- Read, Write, Edit
    def test_read_tool(self):
        self.assertBlocks(self.run_payload({"tool_name": "Read", "tool_input": {"file_path": "/srv/app/.env"}}))
        self.assertPasses(self.run_payload({"tool_name": "Read", "tool_input": {"file_path": "/srv/app/.env.example"}}))
        self.assertPasses(self.run_payload({"tool_name": "Read", "tool_input": {"file_path": "/srv/app/main.py"}}))

    def test_write_literal_key_blocks(self):
        for text in ("KEY = '%s'\n" % FAKE_ANT, "aws = %s" % FAKE_AKIA,
                     "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nxx"):
            self.assertBlocks(self.write("/srv/app/conf.py", text))
        self.assertBlocks(self.run_payload({"tool_name": "Edit", "tool_input": {
            "file_path": "/srv/app/conf.py", "old_string": "x", "new_string": FAKE_ANT}}))
        self.assertBlocks(self.run_payload({"tool_name": "MultiEdit", "tool_input": {
            "file_path": "/srv/app/conf.py", "edits": [{"old_string": "x", "new_string": FAKE_ANT}]}}))

    def test_write_assignment_in_env_profile_settings(self):
        self.assertBlocks(self.write("/srv/app/.env", "DB_PASSWORD=hunter2hunter2hunter2\n"))
        self.assertBlocks(self.write("/home/u/.bashrc", "export OPENAI_API_KEY=abcdefghijklmnop12345\n"))
        self.assertBlocks(self.write("/home/u/.claude/settings.json", '{"env": {"MY_TOKEN": "abcdefghijklmnop12345"}}'))

    def test_write_that_passes(self):
        self.assertPasses(self.write("/srv/app/.env.example", "ANTHROPIC_API_KEY=%s\n" % FAKE_ANT))
        self.assertPasses(self.write("/srv/app/.env", "ANTHROPIC_API_KEY=\n"))
        self.assertPasses(self.write("/home/u/.bashrc", 'export OPENAI_API_KEY="$(harness-vault run X -- true)"\n'))
        self.assertPasses(self.write("/home/u/.bashrc", "export OPENAI_API_KEY=<your key>\n"))
        self.assertPasses(self.write("/srv/app/main.py", "print('hello')\n"))

    # --- contract
    def test_fail_open(self):
        for raw in ("", "not json", "null"):
            r = subprocess.run([sys.executable, str(HOOK)], input=raw, capture_output=True, text=True,
                               env=self.env, timeout=30)
            self.assertEqual(r.returncode, 0)
        self.assertPasses(self.bash("echo 'unterminated"))
        self.assertPasses(self.run_payload({"tool_name": "Glob", "tool_input": {"pattern": ".env"}}))

    def test_journal_line(self):
        self.bash("cat .env")
        self.bash("ls")
        lines = [json.loads(x) for x in self.stats.read_text().splitlines()]
        self.assertEqual([x["hook"] for x in lines], ["secret-plaintext"] * 2)
        self.assertIn("block", json.dumps(lines[0]))
        self.assertIn("pass", json.dumps(lines[1]))


if __name__ == "__main__":
    unittest.main()
