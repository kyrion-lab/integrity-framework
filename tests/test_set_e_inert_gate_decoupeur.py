"""b140 l2d: defects Codex found in segments() / verdict() of hooks/set-e-inert-gate.py.

Each case states what real bash does, then what the gate must say. Pure functions, no subprocess
(except the JSON-shape cases, which go through main()).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from importlib import import_module
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent / "adapters" / "claude-code" / "hooks"
sys.path.insert(0, str(HOOKS))
gate = import_module("set-e-inert-gate")
HOOK = HOOKS / "set-e-inert-gate.py"


def run_raw(payload: str):
    with tempfile.TemporaryDirectory() as state:
        env = dict(os.environ, HARNESS_STATE_DIR=state)
        env.pop("HARNESS_SET_E_INERT_GATE_DISABLE", None)
        return subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True, env=env, timeout=30)


class TestDecoupeur(unittest.TestCase):
    def test_1_herestring_is_not_a_heredoc(self):
        # `cat <<< word` opens nothing: the next line is a real instruction (bash activates errexit)
        self.assertEqual(gate.verdict("cat <<< word\nset -e"), "not-first")

    def test_1b_quoted_heredoc_marker_is_text(self):
        self.assertEqual(gate.verdict("echo '<<EOF'\nset -e"), "not-first")

    def test_2_heredoc_terminator_is_exact(self):
        # ` EOF` (leading space) does NOT close `<<EOF`: the whole body, set -e included, stays body
        self.assertEqual(gate.verdict("cat <<EOF\n EOF\nset -e\nEOF"), "")

    def test_2b_dashed_delimiter(self):
        self.assertEqual(gate.verdict("cat <<'END-OF-DATA'\nset -e\nEND-OF-DATA\nls"), "")

    def test_2c_two_heredocs_one_line(self):
        self.assertEqual(gate.verdict("cat <<A <<B\nset -e\nA\nset -e\nB\nls"), "")

    def test_2d_tab_stripped_terminator(self):
        self.assertEqual(gate.verdict("cat <<-EOF\n\tset -e\n\tEOF\nls"), "")

    def test_3_quoted_punctuation_is_text(self):
        # bash prints `; set -e`: no second instruction
        self.assertEqual(gate.verdict("echo ';' set -e"), "")

    def test_4_comment_keeps_the_line_boundary(self):
        self.assertEqual(gate.verdict("echo hi # comment\nset -e"), "not-first")

    def test_4b_hash_inside_a_word_is_not_a_comment(self):
        self.assertEqual(gate.verdict("echo foo#bar; set -e"), "not-first")

    def test_4c_comment_hides_its_text(self):
        self.assertEqual(gate.verdict("echo hi # ; set -e"), "")

    def test_5_line_continuation(self):
        self.assertEqual(gate.verdict("set \\\n-e; false; echo AFTER"), "first")

    def test_6_assignment_prefix(self):
        self.assertEqual(gate.verdict("X=1 set -e"), "first")

    def test_6b_redirection_prefix(self):
        self.assertEqual(gate.verdict("> /dev/null set -e"), "first")
        self.assertEqual(gate.verdict("2>/dev/null set -e"), "first")

    def test_7_positional_argument_named_dash_e(self):
        # `set value -e`: -e is a positional parameter, errexit stays off
        self.assertEqual(gate.verdict("set value -e"), "")

    def test_7b_last_option_wins(self):
        self.assertEqual(gate.verdict("set -e +e"), "")
        self.assertEqual(gate.verdict("set -o errexit +o errexit"), "")

    def test_7c_still_blocks(self):
        for cmd in ("set -e", "set -eu", "set -o errexit", "set +e -e", "set -eo pipefail", "set -u -e"):
            self.assertEqual(gate.verdict(cmd), "first", cmd)

    def test_8_grammar_error_fails_open(self):
        self.assertEqual(gate.verdict("set -e; if"), "unparsable")

    def test_9_non_object_json_fails_open(self):
        for payload in ("[1, 2]", '"text"', "42", "null"):
            self.assertEqual(run_raw(payload).returncode, 0, payload)

    def test_9b_non_string_command_fails_open(self):
        for cmd in (42, ["set", "-e"], {"a": 1}):
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}})
            self.assertEqual(run_raw(payload).returncode, 0, payload)
        payload = json.dumps({"tool_name": "Bash", "tool_input": "set -e"})
        self.assertEqual(run_raw(payload).returncode, 0, payload)

    def test_10_bash_tool_proof_is_in_the_docstring(self):
        # defect 10: the claim must carry the output measured in the Bash tool itself
        self.assertIn("Bash tool output", gate.__doc__)


if __name__ == "__main__":
    unittest.main()
