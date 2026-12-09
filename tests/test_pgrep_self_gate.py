"""Tests for hooks/pgrep-self-gate.py: the hook runs as a subprocess, gate-stats isolated in a tempdir."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "adapters" / "claude-code" / "hooks" / "pgrep-self-gate.py"


def run(cmd, **env_extra):
    with tempfile.TemporaryDirectory() as state:
        env = dict(os.environ, HARNESS_STATE_DIR=state)
        env.pop("HARNESS_PGREP_SELF_GATE_DISABLE", None)
        env.update(env_extra)
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}})
        return subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True, env=env, timeout=30)


def repaired(cmd):
    r = run(cmd)
    out = r.stdout.strip()
    return json.loads(out)["hookSpecificOutput"]["updatedInput"]["command"] if out else None


class TestPgrepSelfGate(unittest.TestCase):
    def test_repairs_plain_pattern_with_a_class(self):
        self.assertEqual(repaired("pgrep -f tools/bench"), "pgrep -f '[t]ools/bench'")
        self.assertEqual(repaired("while pgrep -f 'x/y'; do sleep 1; done"), "while pgrep -f '[x]/y'; do sleep 1; done")

    def test_blocks_after_command_substitution_semicolon(self):
        # b140 l2c: `);` was one punctuation token, so segments() never cut after `$(...)`
        r = run('P=$(printf x); pgrep -f "$P"')
        self.assertEqual((r.returncode, r.stdout.strip()), (2, ""))

    def test_blocks_when_not_repairable(self):
        r = run("pkill -f '.foo'")
        self.assertEqual((r.returncode, r.stdout.strip()), (2, ""))
        self.assertIn("kill -0", r.stderr)

    def test_passes(self):
        for cmd in ("pgrep -f '[t]ools/bench'", "pgrep nginx", "pgrep -af nginx | head", "echo pgrep -f x"):
            r = run(cmd)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, ""), cmd)

    def test_option_value_is_never_the_pattern(self):
        """`-u alice` / `-u $USER` after the pattern: the value is not the pattern (it was read as one and
        blocked as "alice" / "USER"), and the repair skips a value-taking option placed before the pattern."""
        self.assertEqual(repaired("pgrep -f tools/bench -u alice"), "pgrep -f '[t]ools/bench' -u alice")
        self.assertEqual(repaired("pgrep -f tools/bench -u $USER"), "pgrep -f '[t]ools/bench' -u $USER")
        self.assertEqual(repaired("pgrep -u $USER -f tools/bench"), "pgrep -u $USER -f '[t]ools/bench'")

    def test_value_computed_at_run_time_does_not_match_itself(self):
        """`P=$(cat f)` or `P=\\`cat f\\``: the value is computed at run time, its text is not in the bash -c line.
        An unknown variable stays a block (any doubt = it may match itself)."""
        for cmd in ('P=`cat pat`; pgrep -f "$P"', 'P=$(cat pat)\npgrep -f "$P"'):
            r = run(cmd)
            self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, "", ""), cmd)
        self.assertEqual(run('pgrep -f "$UNKNOWN"').returncode, 2)

    def test_long_option_value_is_never_the_pattern(self):
        self.assertEqual(repaired("pgrep -f tools/bench --euid alice"), "pgrep -f '[t]ools/bench' --euid alice")
        self.assertEqual(repaired("pgrep -f tools/bench --uid $USER"), "pgrep -f '[t]ools/bench' --uid $USER")
        self.assertEqual(repaired("pgrep --euid alice -f tools/bench"), "pgrep --euid alice -f '[t]ools/bench'")
        self.assertEqual(repaired("pgrep -f tools/bench --uid=alice"), "pgrep -f '[t]ools/bench' --uid=alice")

    def test_computed_value_that_may_echo_the_text_is_refused(self):
        """`P=$(printf tools/bench)`: the value is derived from the command text, pgrep finds itself."""
        for cmd in ('P=$(printf tools/bench)\npgrep -f "$P"', 'P=`echo tools/bench`\npgrep -f "$P"'):
            self.assertEqual(run(cmd).returncode, 2, cmd)

    def test_final_dollar_is_an_end_anchor(self):
        """`bench$` ends with an anchor, not a variable: the text `bench$'` of the line does not match it."""
        r = run("while pgrep -f 'tools/bench$'; do sleep 1; done")
        self.assertEqual((r.returncode, r.stdout.strip(), r.stderr), (0, "", ""))

    def test_unparsable_fails_open_and_kill_switch(self):
        self.assertEqual(run("pgrep -f 'unclosed").returncode, 0)
        r = run("pkill -f '.foo'", HARNESS_PGREP_SELF_GATE_DISABLE="1")
        self.assertEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
