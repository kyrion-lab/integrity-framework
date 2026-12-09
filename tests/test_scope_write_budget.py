"""scope-write-gate: the optional distinct-file budget (HARNESS_WRITE_MAX_FILES).

Driven as a subprocess with JSON on stdin, like the real harness.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "adapters" / "claude-code" / "hooks" / "scope-write-gate.py"


class TestScopeWriteBudget(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.work = root / "work"
        self.work.mkdir()
        self.stats = root / "stats.jsonl"
        self.stamp = root / "scope-write.stamp"
        self.env = dict(os.environ)
        self.env.pop("HARNESS_SCOPE_WRITE_GATE_DISABLE", None)
        self.env.update({
            "HARNESS_GATE_STATS": str(self.stats),
            "HARNESS_STATE_DIR": str(root / "state"),
            "HARNESS_WRITE_SCOPE": str(self.work),
            "HARNESS_SCOPE_WRITE_STAMP": str(self.stamp),
            "HARNESS_WRITE_MAX_FILES": "2",
        })

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, name: str, session: str = "s1", **env):
        e = dict(self.env)
        e.update(env)
        payload = {"tool_name": "Write", "session_id": session, "cwd": str(self.work),
                   "tool_input": {"file_path": str(self.work / name), "content": "x"}}
        return subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload),
                              capture_output=True, text=True, env=e, timeout=30)

    def last_stat(self) -> dict:
        return json.loads(self.stats.read_text().splitlines()[-1])

    def test_files_within_budget_pass_silently(self):
        for name in ("a.md", "b.md"):
            r = self.run_hook(name)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stderr, "")
            self.assertEqual(self.last_stat()["result"], "pass")

    def test_one_file_too_many_blocks_with_the_way_out(self):
        self.run_hook("a.md")
        self.run_hook("b.md")
        r = self.run_hook("c.md")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("file budget", r.stderr)
        self.assertIn("rewrites of those stay free", r.stderr)
        self.assertIn("scope-stamp.py", r.stderr)
        stat = self.last_stat()
        self.assertEqual(stat["result"], "block")
        self.assertEqual(stat["check"], "budget")

    def test_rewriting_an_already_touched_file_stays_free(self):
        self.run_hook("a.md")
        self.run_hook("b.md")
        for _ in range(3):
            r = self.run_hook("a.md")
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_budget_is_per_session(self):
        self.run_hook("a.md")
        self.run_hook("b.md")
        r = self.run_hook("c.md", session="s2")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_no_budget_when_unset_or_invalid(self):
        for value in ("", "0", "-3", "many"):
            r = None
            for name in ("a.md", "b.md", "c.md", "d.md"):
                r = self.run_hook(name, session="v" + value, HARNESS_WRITE_MAX_FILES=value)
            self.assertEqual(r.returncode, 0, (value, r.stderr))

    def test_fresh_stamp_lets_the_extra_file_through_traced(self):
        self.run_hook("a.md")
        self.run_hook("b.md")
        self.stamp.write_text(json.dumps({"allowed_prefix": str(self.work),
                                          "reason": "operator GO"}))
        r = self.run_hook("c.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        stat = self.last_stat()
        self.assertEqual(stat["result"], "skip-stamp")
        self.assertEqual(stat["check"], "budget")

    def test_corrupt_ledger_fails_open(self):
        self.run_hook("a.md")
        ledgers = list((Path(self.env["HARNESS_STATE_DIR"]) / "scope-write-touched").glob("*.json"))
        self.assertEqual(len(ledgers), 1)
        ledgers[0].write_text("{not json")
        r = self.run_hook("b.md")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_outside_perimeter_still_blocks_first(self):
        r = subprocess.run(
            [sys.executable, str(HOOK)],
            input=json.dumps({"tool_name": "Write", "session_id": "s1", "cwd": str(self.work),
                              "tool_input": {"file_path": "/etc/elsewhere.conf"}}),
            capture_output=True, text=True, env=self.env, timeout=30)
        self.assertEqual(r.returncode, 2)
        self.assertIn("OUTSIDE this agent's perimeter", r.stderr)


if __name__ == "__main__":
    unittest.main()
