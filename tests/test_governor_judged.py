#!/usr/bin/env python3
"""Regression tests for the defects Codex found in the governor (layer 17).

Each test fails without its fix. Zero network: judges are injected by
environment, state is isolated in a tempdir.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
GOVERNOR = HERE.parent / "core" / "governor"
PROPOSE = GOVERNOR / "propose.py"
TRIAL = GOVERNOR / "trial.py"
EXAMPLE = GOVERNOR / "proposal.example.md"

VIABLE = json.dumps({"verdict": "viable", "reasons": ["ok"],
                     "blind_spots": [], "reservations": []})
REJECTED = json.dumps({"verdict": "rejected", "reasons": ["no"],
                       "blind_spots": [], "reservations": []})
OLD_TRIAL = {"start": "2020-01-01T00:00:00", "end": "2020-01-02T00:00:00"}


def put(path, text: str) -> None:
    with open(str(path), "w", encoding="utf-8") as fh:
        fh.write(text)


def load(name: str):
    """Governor module loaded by path (governor/ is not a package)."""
    sys.path.insert(0, str(GOVERNOR))
    try:
        spec = importlib.util.spec_from_file_location("gj_" + name, GOVERNOR / (name + ".py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(GOVERNOR))


def run(script, args, env_extra):
    env = dict(os.environ, **env_extra)
    return subprocess.run([sys.executable, str(script)] + [str(a) for a in args],
                          capture_output=True, text=True, env=env, timeout=90)


def py(code: str, env_extra: dict, cwd=None):
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          cwd=cwd, env=dict(os.environ, **env_extra), timeout=90)


IMPORT_STATE = "import sys;sys.path.insert(0,%r);import _state;" % str(GOVERNOR)


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {"HARNESS_STATE_DIR": self.tmp.name,
                    "HARNESS_GATE_STATS": os.path.join(self.tmp.name, "stats.log")}
        self.gov = Path(self.tmp.name) / "governor"

    def proposal(self, text):
        path = os.path.join(self.tmp.name, "p.md")
        put(path, text)
        return path


class StateTests(Isolated):
    def test_int_env_unicode_digit_falls_back(self):
        r = py(IMPORT_STATE + "print(_state.int_env('X', 7))", dict(self.env, X="²"))
        self.assertEqual(r.stdout.strip(), "7", r.stderr)

    def test_ledger_bare_filename_and_compact_json(self):
        code = (IMPORT_STATE + "a=_state.ledger_append('t','s','r');"
                "b=_state.ledger_append('t','s','r');print(a,b)")
        env = dict(self.env, HARNESS_GOVERNOR_LEDGER="ledger.out")
        r = py(code, env, cwd=self.tmp.name)
        a, b = r.stdout.split()
        self.assertTrue(a.endswith("-01") and b.endswith("-02"), r.stdout + r.stderr)
        put(os.path.join(self.tmp.name, "ledger.out"),
            json.dumps({"id": a[:-2] + "05"}, separators=(",", ":")) + "\n")
        r = py(code, env, cwd=self.tmp.name)
        self.assertTrue(r.stdout.split()[0].endswith("-06"), r.stdout + r.stderr)

    def test_ledger_write_failure_returns_empty_id(self):
        r = py(IMPORT_STATE + "print(repr(_state.ledger_append('t','s','r')))",
               dict(self.env, HARNESS_GOVERNOR_LEDGER="/proc/nope/l.out"))
        self.assertEqual(r.stdout.strip(), "''", r.stderr)

    def test_propose_exit_1_when_ledger_unwritable(self):
        r = run(PROPOSE, [self.proposal(EXAMPLE.read_text())],
                dict(self.env, HARNESS_GOVERNOR_FAKE_JUDGE1=VIABLE,
                     HARNESS_GOVERNOR_FAKE_JUDGE2=VIABLE,
                     HARNESS_GOVERNOR_LEDGER="/proc/nope/l.out"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)


class JudgesTests(unittest.TestCase):
    def setUp(self):
        self.j = load("judges")

    def test_brace_inside_string_is_parsed(self):
        raw = 'x {"verdict":"viable","reasons":["a } b"],"blind_spots":[],"reservations":[]} y'
        self.assertEqual(self.j.normalize(self.j.extract_json(raw))["verdict"], "viable")

    def test_null_text_block_does_not_raise(self):
        self.assertEqual(self.j.extract_content({"content": [{"text": None}]}), "")

    def test_same_model_refused(self):
        saved = dict(os.environ)
        os.environ.update({"HARNESS_JUDGE1_MODEL": "m1", "HARNESS_JUDGE2_MODEL": "m1",
                           "HARNESS_JUDGE2_URL": "http://127.0.0.1:9/v1"})
        os.environ.pop("HARNESS_GOVERNOR_FAKE_JUDGE2", None)
        try:
            v, why = self.j.judge_http("x")
        finally:
            os.environ.clear()
            os.environ.update(saved)
        self.assertIsNone(v)
        self.assertEqual(why, "same-model-as-judge-1")


class ProposeTests(Isolated):
    def go(self, text, j1=VIABLE, j2=VIABLE):
        return run(PROPOSE, [self.proposal(text)],
                   dict(self.env, HARNESS_GOVERNOR_FAKE_JUDGE1=j1, HARNESS_GOVERNOR_FAKE_JUDGE2=j2))

    def test_empty_required_field_refused(self):
        lines = EXAMPLE.read_text().splitlines()
        text = "\n".join("what:" if l.startswith("what:") else l for l in lines) + "\n"
        r = self.go(text)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("missing field: what", r.stderr + r.stdout)

    def test_field_in_detail_block_does_not_count(self):
        lines = EXAMPLE.read_text().splitlines()
        what = [l for l in lines if l.startswith("what:")][0]
        text = "\n".join(l for l in lines if l != what) + "\n" + what + "\n"
        r = self.go(text)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("missing field: what", r.stderr + r.stdout)

    def test_invalid_touches_refused(self):
        r = self.go(EXAMPLE.read_text().replace("touches: technical", "touches: Life"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("touches", r.stderr + r.stdout)

    def test_rejected_summary_never_announces_build(self):
        r = self.go(EXAMPLE.read_text(), j1=REJECTED, j2=VIABLE)
        self.assertEqual(r.returncode, 0, r.stderr)
        page = next((self.gov / "archive").glob("*.md")).read_text()
        self.assertNotIn("to build", page)
        self.assertIn("killed", page.lower())

    def test_rejected_with_absent_judge_says_killed_not_unconcluded(self):
        self.go(EXAMPLE.read_text(), j1=REJECTED, j2="unavailable")
        page = next((self.gov / "archive").glob("*.md")).read_text()
        self.assertNotIn("nothing was concluded", page)

    def test_new_verdict_removes_stale_queue_copy(self):
        self.go(EXAMPLE.read_text())
        self.assertTrue(list((self.gov / "to-build").glob("*.md")))
        self.go(EXAMPLE.read_text(), j1=REJECTED, j2=VIABLE)
        self.assertFalse(list((self.gov / "to-build").glob("*.md")))
        self.assertTrue(list((self.gov / "archive").glob("*.md")))

    def test_same_second_runs_keep_distinct_verdict_files(self):
        self.go(EXAMPLE.read_text())
        self.go(EXAMPLE.read_text())
        self.assertEqual(len(list((self.gov / "verdicts").glob("*.json"))), 2)


class TrialTests(Isolated):
    def closed_setup(self, stem="g", record=None):
        folder = self.gov / "trials"
        os.makedirs(folder, exist_ok=True)
        put(folder / (stem + ".json"), json.dumps(dict(record or OLD_TRIAL, stem=stem)))
        return folder

    def test_stem_with_path_refused(self):
        r = run(TRIAL, ["--open", "../escape"], self.env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertFalse((Path(self.tmp.name) / "escape.json").exists())

    def test_reopen_running_trial_refused(self):
        run(TRIAL, ["--open", "gate-x"], self.env)
        before = (self.gov / "trials" / "gate-x.json").read_text()
        r = run(TRIAL, ["--open", "gate-x", "--days", "30"], self.env)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual((self.gov / "trials" / "gate-x.json").read_text(), before)

    def test_null_end_does_not_block_other_trials(self):
        folder = self.closed_setup("a-bad", {"start": "x", "end": None})
        self.closed_setup("b-ok")
        run(TRIAL, [], self.env)
        self.assertTrue((folder / "b-ok.json.closed").exists())
        self.assertTrue((folder / "a-bad.json").exists())

    def test_second_closed_trial_keeps_first_report(self):
        for _ in range(2):
            self.closed_setup()
            run(TRIAL, [], self.env)
        self.assertEqual(len(list((self.gov / "awaiting-operator").glob("trial-g*.md"))), 2)

    def test_ledger_failure_leaves_trial_open(self):
        folder = self.closed_setup()
        r = run(TRIAL, [], dict(self.env, HARNESS_GOVERNOR_LEDGER="/proc/nope/l.out"))
        self.assertEqual(r.returncode, 0)
        self.assertTrue((folder / "g.json").exists())
        self.assertFalse((folder / "g.json.closed").exists())


class AuditTests(Isolated):
    def settings(self, data):
        path = os.path.join(self.tmp.name, "settings.json")
        put(path, json.dumps(data))
        return path

    def audit(self, data):
        put(self.env["HARNESS_GATE_STATS"], "")
        return run(GOVERNOR / "audit.py", [],
                   dict(self.env, HARNESS_GOVERNOR_SETTINGS=self.settings(data)))

    def wired(self, command):
        env = dict(self.env, HARNESS_GOVERNOR_SETTINGS=self.settings(
            {"hooks": {"PreToolUse": [{"hooks": [{"command": command}]}]}}))
        r = py("import sys;sys.path.insert(0,%r);import audit;print(sorted(audit.wired_scripts()))"
               % str(GOVERNOR), env)
        return r.stdout.strip() or r.stderr

    def test_malformed_settings_do_not_abort(self):
        r = self.audit({"hooks": {"PreToolUse": [None, {"hooks": [None, 3]}]}})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.gov / "audit-log.jsonl").exists())

    def test_command_with_spaces_in_path(self):
        self.assertEqual(self.wired('python3 "/opt/team gates/check.py"'),
                         "['/opt/team gates/check.py']")

    def test_first_script_after_echo_is_not_taken(self):
        self.assertEqual(self.wired("echo /opt/notes.sh && python3 /opt/check.py"),
                         "['/opt/check.py']")

    def test_deleted_script_is_not_alive(self):
        r = py("import sys;sys.path.insert(0,%r);import audit;"
               "print(audit.is_alive('/nonexistent/gone.py', {'x'}))" % str(GOVERNOR), self.env)
        self.assertEqual(r.stdout.strip(), "False", r.stderr)

    def test_log_failure_returns_1(self):
        os.makedirs(self.gov / "audit-log.jsonl")      # a directory: append fails
        r = self.audit({"hooks": {}})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)


class L17bTests(Isolated):
    """Defects left over from the first Codex pass (lot l17b)."""

    def unreadable_journal(self):
        os.makedirs(self.env["HARNESS_GATE_STATS"])     # a directory: read fails

    def test_judges4_http_total_deadline(self):
        import http.server
        import threading
        import time

        class Drip(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                self.send_response(200)
                self.send_header("Content-Length", "100000")
                self.end_headers()
                try:
                    for _ in range(40):
                        self.wfile.write(b" ")
                        self.wfile.flush()
                        time.sleep(0.25)
                except OSError:
                    pass

            def log_message(self, *a):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Drip)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        saved = dict(os.environ)
        os.environ.update({"HARNESS_JUDGE2_URL": "http://127.0.0.1:%d/v1" % srv.server_port,
                           "HARNESS_JUDGE2_MODEL": "m2", "HARNESS_JUDGE1_MODEL": "m1",
                           "HARNESS_GOVERNOR_TIMEOUT": "1"})
        os.environ.pop("HARNESS_GOVERNOR_FAKE_JUDGE2", None)
        try:
            j = load("judges")
            t0 = time.monotonic()
            v, why = j.judge_http("x")
            took = time.monotonic() - t0
        finally:
            os.environ.clear()
            os.environ.update(saved)
            srv.shutdown()
        self.assertIsNone(v)
        self.assertLess(took, 3.0, "took %.1fs (why=%s)" % (took, why))

    def test_trial7_unreadable_journal_leaves_trial_open(self):
        folder = os.path.join(self.tmp.name, "governor", "trials")
        os.makedirs(folder)
        put(os.path.join(folder, "g.json"), json.dumps(dict(OLD_TRIAL, stem="g")))
        self.unreadable_journal()
        r = run(TRIAL, [], self.env)
        self.assertTrue(os.path.exists(os.path.join(folder, "g.json")), r.stdout)
        self.assertFalse(os.path.exists(os.path.join(folder, "g.json.closed")))
        self.assertIn("journal", r.stdout.lower())

    def audit_run(self, data):
        path = os.path.join(self.tmp.name, "settings.json")
        put(path, json.dumps(data))
        return run(GOVERNOR / "audit.py", [], dict(self.env, HARNESS_GOVERNOR_SETTINGS=path))

    def test_audit5_unreadable_journal_is_reported_not_silent(self):
        script = os.path.join(self.tmp.name, "hook.py")
        put(script, "print('x')\n")
        self.unreadable_journal()
        r = self.audit_run({"hooks": {"PreToolUse": [{"hooks": [{"command": "python3 " + script}]}]}})
        page = (self.gov / "audit-decisions.md").read_text()
        self.assertIn("JOURNAL UNREADABLE", page)
        self.assertNotIn("SILENT", page)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def journal(self, recs):
        put(self.env["HARNESS_GATE_STATS"],
            "".join(json.dumps(r) + "\n" for r in recs))

    def test_audit6_noisy_hook_not_wired_is_not_reported(self):
        from datetime import datetime
        ts = datetime.now().isoformat(timespec="seconds")
        self.journal([{"ts": ts, "hook": "ghost-gate", "result": "block"}] * 12)
        r = self.audit_run({"hooks": {}})
        self.assertNotIn("NOISY", r.stdout)
        self.assertFalse((self.gov / "audit-decisions.md").exists(), r.stdout)

    def test_audit7_samples_are_the_most_recent_by_timestamp(self):
        from datetime import datetime, timedelta
        base = datetime.now() - timedelta(days=1)
        recs = [{"ts": (base + timedelta(minutes=m)).isoformat(timespec="seconds"),
                 "hook": "noisy-gate", "result": "block", "n": m} for m in range(12, 0, -1)]
        recs += [{"ts": (base - timedelta(hours=1)).isoformat(timespec="seconds"),
                  "hook": "noisy-gate", "result": "block", "n": 0}]   # oldest, written last
        self.journal(recs)
        script = os.path.join(self.tmp.name, "noisy-gate.py")
        put(script, "STEM = 'noisy-gate'\n")
        self.audit_run({"hooks": {"PreToolUse": [{"hooks": [{"command": "python3 " + script}]}]}})
        page = (self.gov / "audit-decisions.md").read_text()
        self.assertNotIn('"n": 0', page)
        self.assertIn('"n": 12', page)

    def test_propose5_total_reservation_bound(self):
        spec = load("propose")
        big = {"verdict": "viable", "reasons": [], "blind_spots": [],
               "reservations": ["r" * 1000, "s" * 1000]}
        fields = {k: "x" for k in spec.FIELDS}
        fields["touches"] = "technical"
        out = spec.pitch("slug", fields, big, "", big, "")
        judge_line = [l for l in out.splitlines() if l.startswith("Judges:")][0]
        self.assertLessEqual(len(judge_line), 600, len(judge_line))

    def test_doc4_names_the_tests_for_both_unavailable_directions(self):
        doc = (HERE.parent / "docs" / "governor.md").read_text()
        for name in ("test_t3_judge_two_unavailable", "test_t4_judge_one_unavailable"):
            self.assertIn(name, doc)
            self.assertIn("def " + name, (HERE / "test_governor.py").read_text())

    def test_doc5_warns_that_deleting_trial_file_arms_a_wired_gate(self):
        doc = (HERE.parent / "docs" / "governor.md").read_text()
        self.assertIn("WIRED GATE ARMS", doc)
        self.assertNotIn("files are deleted without consequence", doc)


if __name__ == "__main__":
    unittest.main()
