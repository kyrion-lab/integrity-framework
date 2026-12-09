#!/usr/bin/env python3
"""Layer 11 regression tests (brief 140): one per defect Codex found in
core/canary/canary.py, adapters/claude-code/hooks/subagent-canary.py and _transcript.py."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_subagent_canary_hook as H  # noqa: E402
from test_canary import ev  # noqa: E402

canary = H.canary
from _transcript import assistant_text_blocks, tool_events  # noqa: E402

N = "a1b2c3d4e5f6"


def line(role, content):
    return json.dumps({"message": {"role": role, "content": content}})


def put(path, lines):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


class TestTranscript(unittest.TestCase):
    def test_null_text_does_not_raise(self):
        self.assertEqual(assistant_text_blocks({"message": {"content": [{"type": "text", "text": None}]}}), "")

    def test_null_text_in_tool_result(self):
        evs = [{"message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}},
               {"message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
                                         "content": [{"type": "text", "text": None}, {"type": "text", "text": "ok"}]}]}}]
        self.assertEqual(tool_events(evs)[0]["output"].strip(), "ok")

    def test_non_dict_input_does_not_raise(self):
        evs = [{"message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": ["pwd"]}]}}]
        self.assertEqual(len(tool_events(evs)), 1)

    def test_missing_ids_are_not_paired(self):
        evs = [{"message": {"content": [{"type": "tool_use", "name": "Read", "input": {"file_path": "/a.py"}},
                                        {"type": "tool_result", "content": "unrelated"}]}}]
        self.assertEqual(tool_events(evs)[0]["output"], "")

    def test_failed_edit_does_not_prove_a_write(self):
        evs = [{"message": {"content": [{"type": "tool_use", "id": "t1", "name": "Edit",
                                         "input": {"file_path": "/w/example.py"}}]}},
               {"message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                                         "content": "Edit failed"}]}}]
        v = canary.check_claims(canary.extract_claims("Edited example.py"), tool_events(evs))
        self.assertNotEqual(v[0]["verdict"], "proven")


class TestHookB140(H.HookCase):
    def test_claim_in_earlier_block_is_checked(self):
        p = put(os.path.join(self.tmp.name, "t.jsonl"), [
            line("user", "brief CANARY-NONCE:" + N),
            line("assistant", [{"type": "text", "text": "CANARY-ECHO:" + N + "\nEdited absent.py"}]),
            line("assistant", [{"type": "text", "text": "Done."}])])
        r = self.run_hook({"hook_event_name": "SubagentStop", "transcript_path": p}, CANARY_MODE="block")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_missing_transcript_is_journalled(self):
        r = self.run_hook({"hook_event_name": "SubagentStop", "transcript_path": "/nonexistent/x.jsonl"})
        self.assertEqual(r.returncode, 0)
        self.assertIn("error", self.rows()[0])


class TestCanaryB140(unittest.TestCase):
    def test_echo_exact_line(self):
        self.assertFalse(canary.check_echo("Préface CANARY-ECHO:%s0" % N, N)["passed"])
        self.assertFalse(canary.check_echo("CANARY-ECHO:%s0" % N, N)["passed"])
        self.assertTrue(canary.check_echo("CANARY-ECHO:%s\nok" % N, N)["passed"])

    def test_green_bound_to_every_command(self):
        with tempfile.TemporaryDirectory() as d:
            j = os.path.join(d, "r.jsonl")
            canary.write_receipt(j, N, "pytest tests/", 1)
            canary.write_receipt(j, N, "echo hi", 0)
            self.assertEqual(canary.check_receipts("Tests passed.", j, N)["green_claim"], "contradicted")

    def test_green_retry_of_same_command_is_proven(self):
        with tempfile.TemporaryDirectory() as d:
            j = os.path.join(d, "r.jsonl")
            canary.write_receipt(j, N, "pytest tests/", 1)
            canary.write_receipt(j, N, "pytest tests/", 0)
            self.assertEqual(canary.check_receipts("Tests passed.", j, N)["green_claim"], "proven")

    def test_passed_all_tests_is_a_green_claim(self):
        self.assertEqual(canary.check_receipts("Passed all tests.", "/nonexistent", N)["green_claim"], "unproven")

    def test_commit_prefix_one_way(self):
        c = canary.check_claims(canary.extract_claims("Committed abc123456"), [ev("command", "git log", "abc1234 msg")])
        self.assertEqual(c[0]["verdict"], "contradicted")

    def test_file_claim_not_proven_by_directory_of_same_name(self):
        c = canary.check_claims(canary.extract_claims("Wrote config.py"), [ev("write", "/work/config.py/other.py")])
        self.assertNotEqual(c[0]["verdict"], "proven")

    def test_negated_command_is_no_claim(self):
        self.assertEqual(canary.extract_claims("I never ran `pytest`"), [])

    def test_no_path_relative_in_command(self):
        out = canary.check_doctrine([{"kind": "no-path", "arg": "fixtures"}], [ev("command", "cat fixtures/example.txt")])
        self.assertEqual(len(out), 1)

    def test_doctrine_without_transcript_is_not_a_pass(self):
        self.assertTrue(canary.check_doctrine([{"kind": "no-cmd", "arg": "rm"}], None))
        self.assertEqual(canary.check_doctrine([], None), [])

    def test_all_unverifiable_claims_not_counted_as_success(self):
        row = {"passed": True, "claims": [{"verdict": "unverifiable"}]}
        self.assertIsNone(canary._point_ok(row, "claims"))

    def test_model_named_all_does_not_collide(self):
        table, _ = canary.stats([{"passed": True, "model": "all", "receipts": {"passed": True}}])
        self.assertEqual(table["all"]["passed"], [1, 1])

    def test_last_counts_unreadable_tail_line(self):
        with tempfile.TemporaryDirectory() as d:
            j = os.path.join(d, "a.jsonl")
            put(j, [json.dumps({"passed": True}), '{"passed": tr'])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                canary.main(["stats", "--journal", j, "--last", "1"])
            self.assertIn("0 verdicts, 1 error", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
