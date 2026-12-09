#!/usr/bin/env python3
"""Tests for core/memory/memory_lint.py: each finding is proved to fire AND
to stay quiet on a clean memory. Zero network, everything in a tempdir."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _memfix import index, note, put, wr  # noqa: E402
from _memrun import run  # noqa: E402

TODAY = "2026-06-01"


class TestMemoryLint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mem = self.root / "memory"
        self.mem.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def lint(self):
        return run("lint", str(self.mem), "--today", TODAY)

    def test_clean_memory_is_rc0_with_zero_everywhere(self):
        put(self.mem, "alpha", note("alpha", "See [[beta]]."))
        put(self.mem, "beta", note("beta"))
        index(self.mem, "alpha", "beta")
        r = self.lint()
        self.assertEqual(r.returncode, 0, r.stdout)
        for title in ("dead links", "broken sources", "orphans (in no index)", "to re-verify"):
            self.assertIn("%s: 0" % title, r.stdout)

    def test_dead_link_is_rc1_and_named(self):
        put(self.mem, "alpha", note("alpha", "See [[ghost]]."))
        index(self.mem, "alpha")
        r = self.lint()
        self.assertEqual(r.returncode, 1)
        self.assertIn("alpha -> [[ghost]]", r.stdout)

    def test_link_inside_code_is_an_example_not_a_link(self):
        put(self.mem, "alpha", note("alpha", "Write `[[ghost]]` like this.\n```\n[[other-ghost]]\n```"))
        index(self.mem, "alpha")
        self.assertEqual(self.lint().returncode, 0)

    def test_broken_source_is_rc1_and_a_real_source_is_not(self):
        wr(self.root / "real.txt", "data")
        put(self.mem, "alpha", note("alpha", source="real.txt, gone.txt"))
        index(self.mem, "alpha")
        r = self.lint()
        self.assertEqual(r.returncode, 1)
        self.assertIn("alpha -> gone.txt", r.stdout)
        self.assertNotIn("alpha -> real.txt", r.stdout)

    def test_orphan_and_missing_frontmatter_are_reported_not_blocking(self):
        put(self.mem, "alpha", note("alpha"))
        put(self.mem, "bare", "No frontmatter at all.\n")
        index(self.mem, "alpha")
        r = self.lint()
        self.assertEqual(r.returncode, 0)
        self.assertIn("orphans (in no index): 1", r.stdout)
        self.assertIn("missing name/description: 1", r.stdout)

    def test_note_is_to_reverify_when_date_passed(self):
        put(self.mem, "old", note("old", verified="2026-01-01"))
        put(self.mem, "fresh", note("fresh", verified="2026-05-30"))
        index(self.mem, "old", "fresh")
        r = self.lint()
        self.assertIn("to re-verify: 1", r.stdout)
        self.assertIn("old (verified 151 days ago", r.stdout)

    def test_stale_after_overrides_the_default_window(self):
        put(self.mem, "short", note("short", verified="2026-05-20", stale_after="5"))
        index(self.mem, "short")
        self.assertIn("to re-verify: 1", self.lint().stdout)

    def test_changed_source_makes_the_note_to_reverify_and_verify_clears_it(self):
        src = self.root / "src.txt"
        wr(src, "v1")
        put(self.mem, "alpha", note("alpha", source="src.txt", verified="2020-01-01", stale_after="99999"))
        index(self.mem, "alpha")
        self.assertEqual(run("verify", str(self.mem), "alpha").returncode, 0)
        self.assertIn("to re-verify: 0", self.lint().stdout)
        wr(src, "v2")
        r = self.lint()
        self.assertIn("to re-verify: 1", r.stdout)
        self.assertIn("source changed: src.txt", r.stdout)
        self.assertEqual(run("verify", str(self.mem), "alpha").returncode, 0)
        self.assertIn("to re-verify: 0", self.lint().stdout)

    def test_oversized_index_is_reported(self):
        put(self.mem, "alpha", note("alpha"))
        wr(self.mem / "MEMORY.md", "- [alpha](alpha.md)\n" + "z" * 10_100)
        self.assertIn("index over 10000 bytes: 1", self.lint().stdout)

    def test_neighbors_lists_the_closest_note_first(self):
        put(self.mem, "twin", note("twin", "Postgres backup runs nightly on the staging server."))
        put(self.mem, "far", note("far", "Completely unrelated gardening advice about tomatoes."))
        put(self.mem, "new", note("new", "The postgres backup runs nightly on staging."))
        r = run("neighbors", str(self.mem), "new.md")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.splitlines()[0].split()[-1], "twin.md")

    def test_usage_error_is_rc2(self):
        self.assertEqual(run("lint", str(self.root / "nope")).returncode, 2)
        self.assertEqual(run("bogus", str(self.mem)).returncode, 2)


if __name__ == "__main__":
    unittest.main()
