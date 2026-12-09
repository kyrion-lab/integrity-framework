#!/usr/bin/env python3
"""Tests for hooks/grep-quantifier-gate.py. Zero network: the hook runs as a
subprocess with the JSON payload on stdin, exactly like under the real
harness; gate-stats isolated in a tempdir."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "adapters" / "claude-code" / "hooks" / "grep-quantifier-gate.py"

KILLER = ".{0,20}X.{0,20}"          # the measured 2 GB pattern (ERE form)
KILLER_BRE = r".\{0,20\}X.\{0,20\}"  # same pattern, escaped BRE form


def run_hook(stdin_text: str, env_extra: dict) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("HARNESS_GREP_QUANTIFIER_GATE_DISABLE", None)  # isolate from caller
    env.update(env_extra)
    return subprocess.run([sys.executable, str(HOOK)], input=stdin_text,
                          capture_output=True, text=True, env=env, timeout=30)


def bash_payload(cmd: str) -> str:
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}})


class TestGrepQuantifierGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stats = Path(self.tmp.name) / "stats.jsonl"
        self.env = {"HARNESS_GATE_STATS": str(self.stats)}

    def tearDown(self):
        self.tmp.cleanup()

    def last_stat(self) -> dict:
        lines = self.stats.read_text(encoding="utf-8").strip().splitlines()
        return json.loads(lines[-1])

    def test_nominal_grep_passes(self):
        """An ordinary grep, with no bounded quantifier, goes through."""
        r = run_hook(bash_payload("grep -rn 'def main' hooks/ | head -20"),
                     self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertEqual(self.last_stat()["result"], "pass")

    def repaired(self, cmd: str, env=None):
        r = run_hook(bash_payload(cmd), env or self.env)
        self.assertEqual(r.returncode, 0, f"{cmd!r}: {r.stderr}")
        self.assertEqual(r.stderr, "")
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertNotIn("permissionDecision", out)
        self.assertEqual(self.last_stat()["result"], "repair")
        return out["updatedInput"]["command"]

    def test_two_bounded_quantifiers_repaired_to_command_grep(self):
        """The measured killer pattern: rewritten to the system GNU grep by
        updatedInput (exit 0, no permissionDecision), stat `repair`."""
        self.assertEqual(self.repaired("grep -E '%s' notes.txt" % KILLER),
                         "command grep -E '%s' notes.txt" % KILLER)

    def test_unrepairable_blocks_with_message(self):
        """eval has no safe mechanical rewrite: blocked, exit 2, actionable
        stderr, stat logged with the truncated command and the pattern."""
        cmd = "eval \"grep -E '%s' notes.txt\"" % KILLER
        r = run_hook(bash_payload(cmd), self.env)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertIn("BLOCKED (ugrep quantifier gate", r.stderr)
        self.assertIn("add -P", r.stderr)
        self.assertIn("command grep", r.stderr)
        self.assertIn("HARNESS_GREP_QUANTIFIER_GATE_DISABLE=1", r.stderr)
        line = self.last_stat()
        self.assertEqual(line["result"], "block")
        self.assertIn("eval", line["cmd"])
        self.assertIn("{0,20}", line["pattern"])

    def test_no_repair_switch_blocks_instead(self):
        """A host that ignores updatedInput: HARNESS_GREP_QUANTIFIER_GATE_NO_REPAIR=1
        keeps the plain block."""
        env = dict(self.env, HARNESS_GREP_QUANTIFIER_GATE_NO_REPAIR="1")
        r = run_hook(bash_payload("grep -E '%s' notes.txt" % KILLER), env)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertEqual(self.last_stat()["result"], "block")

    def test_escaped_bre_and_pipeline_variants_repaired(self):
        """The escaped BRE form kills too, and a grep in any pipeline segment,
        backtick substitution, quoted head or behind a keyword is the same
        shadow function: each one is rewritten in place."""
        cases = {
            "grep '%s' notes.txt" % KILLER_BRE: "command grep '%s' notes.txt" % KILLER_BRE,
            "cat notes.txt | grep -E '%s'" % KILLER: "cat notes.txt | command grep -E '%s'" % KILLER,
            "echo ok && grep -E '%s' notes.txt" % KILLER: "echo ok && command grep -E '%s' notes.txt" % KILLER,
            # the backtick that opens the substitution must survive the rewrite
            "out=`grep -E '%s' notes.txt`" % KILLER: "out=`command grep -E '%s' notes.txt`" % KILLER,
            "x=$(grep -E '%s' notes.txt)" % KILLER: "x=$(command grep -E '%s' notes.txt)" % KILLER,
            "'grep' -E '%s' notes.txt" % KILLER: "command grep -E '%s' notes.txt" % KILLER,
            "time grep -E '%s' notes.txt" % KILLER: "time command grep -E '%s' notes.txt" % KILLER,
            "\\grep -E '%s' notes.txt" % KILLER: "command grep -E '%s' notes.txt" % KILLER,
        }
        for cmd, want in cases.items():
            with self.subTest(cmd=cmd):
                self.assertEqual(self.repaired(cmd), want)

    def test_newline_is_a_separator(self):
        """A grep on a later line is judged on its own (shlex alone glued it to
        the first command, and it was never seen)."""
        cmd = "echo start\ngrep -E '%s' notes.txt" % KILLER
        self.assertEqual(self.repaired(cmd),
                         "echo start\ncommand grep -E '%s' notes.txt" % KILLER)

    def test_heredoc_body_is_data(self):
        """A heredoc body is stdin of another process (GNU grep in a child
        shell): never judged, never edited. A dangerous grep after it is still
        repaired, and the body stays byte for byte."""
        body = "grep -E '%s' f\n" % KILLER
        innocent = "bash <<'EOF'\n" + body + "EOF"
        r = run_hook(bash_payload(innocent), self.env)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertEqual(self.last_stat()["result"], "pass")
        mixed = "cat <<EOF > s.sh\n" + body + "EOF\ngrep -E '%s' notes.txt" % KILLER
        self.assertEqual(self.repaired(mixed),
                         "cat <<EOF > s.sh\n" + body + "EOF\ncommand grep -E '%s' notes.txt" % KILLER)

    def test_unparsable_line_judged_per_pipeline_stage(self):
        """An unparsable line (an escaped quote inside double quotes) is cut
        by pipeline stage: two greps with ONE big quantifier each pass, a
        stage with two is repaired when every quote pairs up."""
        two_stages = "grep -E \"a\\\"{0,20}\" f | grep -E 'b{0,20}'"
        r = run_hook(bash_payload(two_stages), self.env)
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)
        self.assertEqual(self.last_stat()["result"], "pass")
        one_stage = "grep -E \"a\\\"{0,20}X{0,20}\" f | head"
        self.assertEqual(self.repaired(one_stage), "command " + one_stage)

    def test_proven_innocent_paths_pass(self):
        """Measured innocents that must NOT be blocked: the -P and -F escape
        hatches, execvp wrappers and absolute paths (GNU grep from PATH), and
        child scripts (shell functions are not exported)."""
        for cmd in ("grep -P '%s' notes.txt" % KILLER,
                    "grep -F '%s' notes.txt" % KILLER,
                    "grep --perl-regexp '%s' notes.txt" % KILLER,
                    "command grep -E '%s' notes.txt" % KILLER,
                    "sudo grep -E '%s' /var/log/syslog" % KILLER,
                    "xargs grep -E '%s'" % KILLER,
                    "/usr/bin/grep -E '%s' notes.txt" % KILLER,
                    "bash scan.sh"):
            with self.subTest(cmd=cmd):
                r = run_hook(bash_payload(cmd), self.env)
                self.assertEqual(r.returncode, 0, f"{cmd!r}: {r.stderr}")
                self.assertEqual(r.stderr, "")
                self.assertEqual(self.last_stat()["result"], "pass")

    def test_fail_open_on_unreadable_stdin(self):
        """Garbage on stdin: never block blindly; the fail-open is logged."""
        r = run_hook("this is not json", self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertEqual(self.last_stat()["result"], "fail-open")

    def test_edge_below_threshold_or_single_quantifier_passes(self):
        """The blast is 2^min(N,M) with TWO overlapping bounded quantifiers:
        one quantifier alone, or two small ones, stay under the threshold."""
        for cmd in ("grep -E '.{0,20}X' notes.txt",
                    "grep -E 'a{0,3}b{0,3}' notes.txt",
                    "grep -E '[0-9]{4}-[0-9]{2}' notes.txt"):
            with self.subTest(cmd=cmd):
                r = run_hook(bash_payload(cmd), self.env)
                self.assertEqual(r.returncode, 0, f"{cmd!r}: {r.stderr}")
                self.assertEqual(self.last_stat()["result"], "pass")

    def test_edge_unparsable_line_blocks_conservatively(self):
        """Unclosed quote = shlex ValueError = coarse whole-line rule. Opposite
        trade-off from most gates, on purpose: a false positive costs one
        rewrite, a false negative costs a production pane."""
        r = run_hook(bash_payload("grep -E '%s notes.txt" % KILLER), self.env)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("BLOCKED (ugrep quantifier gate", r.stderr)
        self.assertEqual(self.last_stat()["result"], "block")

    def test_kill_switch_disarms_for_the_session(self):
        """HARNESS_GREP_QUANTIFIER_GATE_DISABLE=1 lets even a real hit through."""
        env = dict(self.env, HARNESS_GREP_QUANTIFIER_GATE_DISABLE="1")
        r = run_hook(bash_payload("grep -E '%s' notes.txt" % KILLER), env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.last_stat()["result"], "skip-disabled")

    def blocked(self, cmd: str):
        r = run_hook(bash_payload(cmd), self.env)
        self.assertEqual(r.returncode, 2, f"{cmd!r}: {r.stdout}")
        self.assertEqual(r.stdout, "")
        self.assertEqual(self.last_stat()["result"], "block")

    def test_partial_repair_is_refused(self):
        """One dangerous grep repaired, the same grep in a backtick substitution inside double quotes
        left intact: refuse, never hand back a half-repaired command."""
        self.blocked("grep -E '%s' a; echo \"`grep -E '%s' b`\"" % (KILLER, KILLER))

    def test_grep_as_literal_argument_is_not_a_command(self):
        """printf with a literal `grep` argument: never insert `command` among its arguments."""
        cmd = "printf '%%s\\n' \"a\\\"\" grep -E '%s'" % KILLER
        self.blocked(cmd)

    def test_quoted_heredoc_operator_is_not_a_heredoc(self):
        """`<<EOF` inside quotes is text: the grep that follows stays judged."""
        self.assertEqual(self.repaired("echo '<<EOF'\ngrep -E '%s' f\nEOF\n" % KILLER),
                         "echo '<<EOF'\ncommand grep -E '%s' f\nEOF\n" % KILLER)

    def test_quoted_hyphen_delimiter_masks_the_body(self):
        """<<'END-DATA' is a real heredoc: its body is data, never rewritten."""
        cmd = "cat <<'END-DATA'\ngrep -E '%s' f\nEND-DATA\n" % KILLER
        r = run_hook(bash_payload(cmd), self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertEqual(self.last_stat()["result"], "pass")

    def test_repair_result_is_in_the_written_vocabulary(self):
        """The journal value `repair` is part of the closed vocabulary of CONTRIBUTING.md."""
        text = (HERE.parent / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertIn("| `repair` |", text)

    def test_doc_does_not_claim_unproven_host_execution(self):
        """The gate page states what is measured (updatedInput returned), not that the host runs it."""
        text = (HERE.parent / "docs" / "gates" / "grep-quantifier-gate.md").read_text(encoding="utf-8")
        self.assertNotIn("the Bash tool runs the rewritten command", text)
        self.assertIn("not proven", text)

    def test_non_bash_tool_ignored(self):
        """Other tools are out of scope: exit 0, allowed, and STILL journaled.
        A gate that stays silent on a path cannot be told apart from a
        gate that is dead, which is what the coverage check looks for. Writing the
        killer pattern INTO a script file is legitimate."""
        payload = json.dumps({"tool_name": "Write",
                              "tool_input": {"file_path": "/tmp/scan.sh",
                                             "content": "grep -E '%s' f\n"
                                                        % KILLER}})
        r = run_hook(payload, self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        line = json.loads(
            self.stats.read_text(encoding="utf-8").strip().splitlines()[-1])
        self.assertEqual(line["hook"], "grep-quantifier")
        self.assertEqual(line["result"], "skip-not-bash")


if __name__ == "__main__":
    unittest.main(verbosity=2)
