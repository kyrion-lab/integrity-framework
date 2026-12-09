#!/usr/bin/env python3
"""Tests for memory-neighbors-gate.py: advises on a NEW note, stays silent
elsewhere, never blocks. Hook run as a subprocess, journal in a tempdir."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "adapters" / "claude-code" / "hooks" / "memory-neighbors-gate.py"


class TestMemoryNeighborsGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mem = Path(self.tmp.name) / "memory"
        self.mem.mkdir()
        (self.mem / "backup.md").write_text(
            "---\nname: backup\ndescription: nightly backup\n---\nPostgres backup runs nightly on staging.\n",
            encoding="utf-8")
        self.stats = Path(self.tmp.name) / "stats.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, path, content, tool="Write", raw=None):
        payload = raw if raw is not None else json.dumps(
            {"tool_name": tool, "tool_input": {"file_path": str(path), "content": content}})
        return subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True,
                              env=dict(os.environ, HARNESS_GATE_STATS=str(self.stats)), timeout=30)

    def last(self):
        return json.loads(self.stats.read_text(encoding="utf-8").strip().splitlines()[-1])["result"]

    def test_new_note_gets_its_closest_neighbor(self):
        r = self.run_hook(self.mem / "new.md", "The postgres backup runs nightly on staging servers.")
        self.assertEqual(r.returncode, 0)
        ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("backup.md", ctx)
        self.assertEqual(self.last(), "advise")

    def test_unrelated_new_note_gets_no_advice(self):
        r = self.run_hook(self.mem / "new.md", "Zebras graze quietly.")
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.last(), "pass-no-neighbor")

    def test_shared_frontmatter_keys_do_not_make_neighbors(self):
        fm = "---\nname: zebra\ndescription: d zebra\ntype: project\nverified: 2026-05-20\n---\n"
        (self.mem / "other.md").write_text(
            "---\nname: other\ndescription: d other\ntype: project\nverified: 2026-05-20\n---\nPostgres backup nightly.\n",
            encoding="utf-8")
        r = self.run_hook(self.mem / "zebra.md", fm + "Zebras graze quietly.\n")
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.last(), "pass-no-neighbor")

    def test_existing_note_is_left_alone(self):
        r = self.run_hook(self.mem / "backup.md", "Postgres backup runs nightly on staging.")
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.last(), "skip-existing-note")

    def test_index_and_non_memory_paths_are_left_alone(self):
        for target in (self.mem / "MEMORY.md", self.mem / "index-x.md", Path(self.tmp.name) / "docs" / "n.md"):
            r = self.run_hook(target, "Postgres backup runs nightly on staging.")
            self.assertEqual((r.returncode, r.stdout), (0, ""), target)
            self.assertEqual(self.last(), "skip-not-memory-note")

    def test_other_tool_is_left_alone(self):
        r = self.run_hook(self.mem / "new.md", "x", tool="Edit")
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.last(), "skip-not-write")

    def test_garbage_payload_fails_open(self):
        r = self.run_hook(self.mem / "new.md", "", raw="{not json")
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertEqual(self.last(), "fail-open")


if __name__ == "__main__":
    unittest.main()
