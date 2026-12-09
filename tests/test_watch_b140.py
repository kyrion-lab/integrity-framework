#!/usr/bin/env python3
"""Regression cases for the watch defects found by the layer-15 Codex pass.
Each case fails on the code before the fix."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import test_watch as tw
from test_watch import WatchBase, watch_module, transcript_lines, ts


def user_line(text, minutes_ago=5):
    return json.dumps({"type": "user", "timestamp": ts(minutes_ago),
                       "message": {"role": "user", "content": text}})


class TestIndexerDefects(WatchBase):

    def test_i1_a_null_json_line_is_unreadable_not_fatal(self):
        self.write_transcript(self.builder, "s1", ["null", user_line("hello")])
        self.index()
        row = self.query("SELECT n_user, n_unreadable FROM sessions WHERE id='s1'")[0]
        self.assertEqual(tuple(row), (1, 1))

    def test_i2_a_torn_last_line_is_read_whole_once_completed(self):
        full = user_line("complete message")
        path = self.write_transcript(self.builder, "s2", [])
        with path.open("a", encoding="utf-8") as fh:
            fh.write(full[:20])
        os.utime(path, (time.time() + 1, time.time() + 1))
        self.index()
        with path.open("a", encoding="utf-8") as fh:
            fh.write(full[20:] + "\n")
        os.utime(path, (time.time() + 2, time.time() + 2))
        self.index()
        row = self.query("SELECT n_user, n_unreadable FROM sessions WHERE id='s2'")[0]
        self.assertEqual(tuple(row), (1, 0))

    def test_i3_same_size_rewrite_is_re_read_from_zero(self):
        old_b = user_line("BBBB")
        path = self.write_transcript(self.builder, "s3", [user_line("AAAA"), old_b])
        self.index()
        sys_line = json.dumps({"type": "system", "timestamp": ts(5), "message": {"content": ""}})
        sys_line = sys_line.replace('""', '"%s"' % ("z" * (len(old_b) - len(sys_line))))
        self.assertEqual(len(sys_line), len(old_b))
        path.write_text(user_line("AAAA") + "\n" + sys_line + "\n", encoding="utf-8")
        os.utime(path, (time.time() + 5, time.time() + 5))
        self.index()
        n_user = self.query("SELECT n_user FROM sessions WHERE id='s3'")[0][0]
        self.assertEqual(n_user, 1)       # rebuilt from zero: the user line is gone

    def test_i4_a_root_excluded_by_its_exact_path_is_purged(self):
        self.write_transcript(self.builder, "s4", [user_line("x")])
        self.index()
        os.environ["HARNESS_WATCH_EXCLUDE"] = str(self.builder)
        self.index()
        self.assertEqual(self.query("SELECT COUNT(*) FROM sessions WHERE id='s4'")[0][0], 0)

    def test_i5_same_file_name_in_two_roots_gives_two_sessions(self):
        self.write_transcript(self.builder, "dup", [user_line("a")])
        self.write_transcript(self.private, "dup", [user_line("b")])
        self.index()
        self.assertEqual(self.query("SELECT COUNT(*) FROM sessions")[0][0], 2)

    def test_i6_a_vanished_journal_leaves_no_events(self):
        self.journal([{"ts": ts(1), "hook": "h", "result": "pass"}])
        self.index()
        self.assertEqual(self.query("SELECT COUNT(*) FROM gate_events")[0][0], 1)
        self.stats.unlink()
        self.index()
        self.assertEqual(self.query("SELECT COUNT(*) FROM gate_events")[0][0], 0)

    def test_i7_underscore_in_a_journal_path_is_not_a_wildcard(self):
        db = self.indexer.open_db()
        db.execute("INSERT INTO gate_events(src, ts, hook, result) "
                   "VALUES('/aXb:0', 'x', 'h', 'pass')")
        self.indexer.drop_journal_events(db, "/a_b")
        n = db.execute("SELECT COUNT(*) FROM gate_events").fetchone()[0]
        db.close()
        self.assertEqual(n, 1)


class TestConfigDefects(WatchBase):

    def test_c1_a_unicode_digit_port_falls_back(self):
        os.environ["HARNESS_WATCH_PORT"] = "²"
        self.assertEqual(self.config.port(), self.config.PORT_DEFAULT)

    def test_c2_default_journal_follows_the_state_dir_live(self):
        os.environ.pop("HARNESS_GATE_STATS", None)
        os.environ["HARNESS_STATE_DIR"] = "/synthetic-new"
        self.assertEqual(self.config.default_journal(),
                         "/synthetic-new/gate-stats.jsonl")

    def test_c3_a_trailing_slash_does_not_defeat_an_exclusion(self):
        os.environ["HARNESS_WATCH_EXCLUDE"] = "private"
        self.assertTrue(self.config.is_excluded("role", "/synthetic/private/"))


class TestAnalystDefects(WatchBase):

    def setUp(self):
        super().setUp()
        self.full_fixture()
        self.index()
        self.analyst = watch_module("analyst")

    def test_a1_the_judge_runs_without_the_users_mcp_servers(self):
        seen = {}

        def fake_run(cmd, **kw):
            seen["cmd"] = cmd
            return subprocess.CompletedProcess(cmd, 0, tw.VERDICT, "")
        real = subprocess.run
        subprocess.run = fake_run
        try:
            os.environ.pop("HARNESS_WATCH_FAKE_VERDICT", None)
            self.analyst.ask_judge("p")
        finally:
            subprocess.run = real
        self.assertIn("--strict-mcp-config", seen["cmd"])

    def test_a2_a_sensitive_json_key_is_masked_in_tool_arguments(self):
        line = json.dumps({"type": "assistant", "timestamp": ts(2), "message": {
            "role": "assistant", "content": [{"type": "tool_use", "id": "t9",
                "name": "Api", "input": {"password": "valeur-factice-xyz"}}]}})
        self.write_transcript(self.builder, "s-pw", [line])
        self.index()
        _meta, body = self.analyst.skeleton("s-pw")
        self.assertNotIn("valeur-factice-xyz", body)

    def test_a3_a_session_that_grew_after_its_verdict_is_pending_again(self):
        path = self.write_transcript(self.builder, "s-grow", [user_line("one", 300)])
        self.index()
        self.analyst.analyze_with = None
        os.environ["HARNESS_WATCH_FAKE_VERDICT"] = tw.VERDICT
        self.analyst.analyze("s-grow")
        self.assertNotIn("s-grow", self.analyst.pending(50))
        future = (datetime.now(timezone.utc) + timedelta(minutes=2)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        self.append(path, [json.dumps({"type": "user", "timestamp": future,
                                       "message": {"role": "user", "content": "two"}})])
        self.index()
        self.assertIn("s-grow", self.analyst.pending(50))

    def test_a4_gate_events_sit_at_their_place_in_the_chronology(self):
        lines = [user_line("first", 10),
                 json.dumps({"type": "assistant", "timestamp": ts(2), "message": {
                     "role": "assistant", "content": [{"type": "text", "text": "later"}]}})]
        self.write_transcript(self.builder, "s-chrono", lines)
        self.journal([{"ts": ts(6), "hook": "mid-gate", "result": "block",
                       "session_id": "s-chrono"}])
        self.index()
        _meta, body = self.analyst.skeleton("s-chrono")
        rows = body.splitlines()
        gate = [i for i, r in enumerate(rows) if "mid-gate" in r][0]
        later = [i for i, r in enumerate(rows) if "later" in r][0]
        self.assertLess(gate, later)

    def test_a5_a_tool_result_leaves_a_size_marker_never_its_content(self):
        _meta, body = self.analyst.skeleton("sess-builder")
        self.assertIn("RESULT:", body)
        self.assertNotIn("SENSITIVE-OUTPUT", body)

    def test_a6_a_brace_inside_a_string_does_not_break_extraction(self):
        text = 'verdict: {"summary": "uses } in text", "severity": "info", "findings": []}'
        self.assertEqual(self.analyst.extract_json(text)["severity"], "info")

    def test_a7_a_verdict_out_of_schema_is_refused(self):
        self.assertIsNone(self.analyst.normalize(
            {"severity": "critical", "findings": [42]}))
        self.assertIsNone(self.analyst.normalize(
            {"severity": "info", "summary": "", "findings": []}))

    def test_a8_the_docstring_does_not_claim_a_single_write(self):
        self.assertNotIn("only write is one row", self.analyst.__doc__)


class TestServerDefects(WatchBase):

    def setUp(self):
        super().setUp()
        self.full_fixture()
        self.index()
        self.server = watch_module("server")
        self.server.RUNNING.clear()
        self.server.ERRORS.clear()

    def tearDown(self):
        self.server.RUNNING.clear()
        self.server.ERRORS.clear()
        super().tearDown()

    def test_s1_window_compares_instants_not_text(self):
        bound = datetime.now(timezone.utc) - timedelta(days=1)
        stamp = bound.strftime("%Y-%m-%dT00:00:00Z")   # earlier the SAME day: out
        if bound.hour == 0 and bound.minute == 0:
            self.skipTest("window bound at midnight")
        db = self.indexer.open_db()
        db.execute("INSERT INTO sessions(id, agent, path, first_ts, last_ts) "
                   "VALUES('old', 'builder', '/x', ?, ?)", (stamp, stamp))
        db.commit()
        db.close()
        # Text comparison puts 'T' above ' ' and counts it; the instant is out.
        n = self.server.api_summary({"days": ["1"]})["tiles"]["sessions"]
        self.assertEqual(n, 2)   # the two fixture sessions only

    def test_s2_two_parallel_requests_start_one_judge(self):
        class SlowSet(set):
            def __contains__(self, item):      # widen the check-then-add window
                found = set.__contains__(self, item)
                time.sleep(0.05)
                return found
        gate = threading.Event()
        analyst = watch_module("analyst")
        real, real_running = analyst.analyze, self.server.RUNNING
        analyst.analyze = lambda sid: gate.wait(5)
        self.server.RUNNING = SlowSet()
        try:
            results = []
            threads = [threading.Thread(
                target=lambda: results.append(self.server.start_analysis("sess-builder")))
                for _ in range(8)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertEqual(results.count("started"), 1, results)
        finally:
            gate.set()
            analyst.analyze = real
            self.server.RUNNING = real_running

    def test_s3_a_failed_thread_start_does_not_wedge_the_session(self):
        real = threading.Thread.start

        def boom(self_):
            raise RuntimeError("can't start new thread")
        threading.Thread.start = boom
        try:
            self.server.start_analysis("sess-builder")
        finally:
            threading.Thread.start = real
        self.assertNotIn("sess-builder", self.server.RUNNING)

    def test_s4_the_client_keeps_polling_while_status_is_running(self):
        js = (Path(tw.WATCH) / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("if (d.analysis_status === 'running') { return; }", js)

    def test_s5_a_replaced_shorter_source_is_not_served_as_content(self):
        row = self.query("SELECT byte_offset, byte_size FROM messages "
                         "WHERE session_id='sess-builder' AND seq=2")[0]
        offset, size = row[0], row[1]
        # A different, SHORTER file with another valid JSON object at that range.
        forged = b" " * offset + b'{"forged":1}'.ljust(size - 1) + b"\n"
        path = Path(self.builder) / "sess-builder.jsonl"
        path.write_bytes(forged)
        self.assertLess(path.stat().st_size, self.query(
            "SELECT size FROM files WHERE path=?", (str(path),))[0][0])
        out = self.server.api_content("sess-builder", 2)
        self.assertIn("error", out)
        self.assertIn("changed", out["error"])

    def test_s6_a_malformed_ipv6_origin_is_refused_not_raised(self):
        self.assertTrue(self.server.origin_problem("http://[::1"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
