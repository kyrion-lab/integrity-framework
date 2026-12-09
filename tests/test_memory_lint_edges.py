#!/usr/bin/env python3
"""Edge cases of core/memory/memory_lint.py: sources, fingerprints, links,
indexes, verify targets, argument handling. Zero network, tempdir only."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _memfix import index, note, put, wr  # noqa: E402
from _memrun import run  # noqa: E402

TODAY = "2026-06-01"


class TestMemoryLintEdges(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mem = self.root / "memory"
        self.mem.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def lint(self):
        return run("lint", str(self.mem), "--today", TODAY)

    def test_url_source_is_not_a_file(self):
        put(self.mem, "alpha", note("alpha", source="https://example.org/evidence"))
        index(self.mem, "alpha")
        r = self.lint()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("broken sources: 0", r.stdout)

    def test_bare_name_source_that_is_missing_is_broken(self):
        put(self.mem, "alpha", note("alpha", source="README"))
        index(self.mem, "alpha")
        r = self.lint()
        self.assertEqual(r.returncode, 1)
        self.assertIn("alpha -> README", r.stdout)

    def test_free_text_source_is_not_a_file(self):
        put(self.mem, "alpha", note("alpha", source="chat 5498"))
        index(self.mem, "alpha")
        self.assertEqual(self.lint().returncode, 0)

    def test_inline_yaml_list_source_keeps_each_path(self):
        wr(self.root / "a.txt", "a")
        wr(self.root / "b.txt", "b")
        put(self.mem, "alpha", note("alpha", source="[a.txt, b.txt]"))
        index(self.mem, "alpha")
        r = self.lint()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("broken sources: 0", r.stdout)

    def test_source_without_fingerprint_is_to_reverify(self):
        wr(self.root / "real.txt", "data")
        put(self.mem, "alpha", note("alpha", source="real.txt", verified="2026-05-30"))
        index(self.mem, "alpha")
        r = self.lint()
        self.assertIn("to re-verify: 1", r.stdout)
        self.assertIn("no fingerprint: real.txt", r.stdout)

    def test_verify_refuses_a_note_with_a_missing_source(self):
        wr(self.root / "real.txt", "data")
        text = note("alpha", source="gone.txt, real.txt")
        put(self.mem, "alpha", text)
        index(self.mem, "alpha")
        r = run("verify", str(self.mem), "alpha")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertNotIn("verified: alpha", r.stdout)
        self.assertEqual((self.mem / "alpha.md").read_text(encoding="utf-8"), text)

    def test_directory_fingerprint_sees_a_name_content_shift(self):
        d = self.root / "d"
        d.mkdir()
        wr(d / "a", "bc")
        put(self.mem, "alpha", note("alpha", source="d/", verified="2026-05-30"))
        index(self.mem, "alpha")
        self.assertEqual(run("verify", str(self.mem), "alpha").returncode, 0)
        self.assertIn("to re-verify: 0", self.lint().stdout)
        (d / "a").unlink()
        wr(d / "ab", "c")
        self.assertIn("source changed", self.lint().stdout)

    def test_dead_link_in_an_index_is_found(self):
        put(self.mem, "alpha", note("alpha"))
        wr(self.mem / "MEMORY.md", "- [alpha](alpha.md)\nSee [[ghost]].\n")
        r = self.lint()
        self.assertEqual(r.returncode, 1)
        self.assertIn("MEMORY.md -> [[ghost]]", r.stdout)

    def test_orphan_is_not_hidden_by_a_longer_filename(self):
        put(self.mem, "alpha", note("alpha"))
        put(self.mem, "beta-alpha", note("beta-alpha"))
        index(self.mem, "beta-alpha")
        r = self.lint()
        self.assertIn("orphans (in no index): 1", r.stdout)
        self.assertIn("  alpha", r.stdout.splitlines())

    def test_link_inside_a_tilde_fence_is_an_example(self):
        put(self.mem, "alpha", note("alpha", "~~~\n[[ghost]]\n~~~"))
        index(self.mem, "alpha")
        self.assertEqual(self.lint().returncode, 0)

    def test_verify_targets_the_note_named_by_its_path(self):
        for sub in ("a", "b"):
            (self.mem / sub).mkdir()
            wr(self.mem / sub / "same.md", note("same-" + sub, verified="2020-01-01"))
        r = run("verify", str(self.mem), "a/same.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("2020-01-01", (self.mem / "a" / "same.md").read_text(encoding="utf-8"))
        self.assertIn("2020-01-01", (self.mem / "b" / "same.md").read_text(encoding="utf-8"))

    def test_verify_by_an_ambiguous_name_touches_nothing(self):
        for sub in ("a", "b"):
            (self.mem / sub).mkdir()
            wr(self.mem / sub / "same.md", note("same-" + sub, verified="2020-01-01"))
        r = run("verify", str(self.mem), "same.md")
        self.assertEqual(r.returncode, 2)
        for sub in ("a", "b"):
            self.assertIn("2020-01-01", (self.mem / sub / "same.md").read_text(encoding="utf-8"))

    def test_bad_arguments_are_rc2(self):
        put(self.mem, "alpha", note("alpha"))
        index(self.mem, "alpha")
        for args in (["--today", "oops"], ["--root"], ["--unknown"], ["--today"]):
            r = run("lint", str(self.mem), *args)
            self.assertEqual(r.returncode, 2, args)

    def test_neighbors_ignores_the_frontmatter_vocabulary(self):
        put(self.mem, "zebra", note("zebra", "Zebras graze quietly."))
        put(self.mem, "backup", note("backup", "Postgres backup runs nightly."))
        r = run("neighbors", str(self.mem), "zebra.md")
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_verify_stamps_the_date(self):
        from datetime import date
        put(self.mem, "alpha", note("alpha", verified="2020-01-01", stale_after="99999"))
        index(self.mem, "alpha")
        self.assertEqual(run("verify", str(self.mem), "alpha").returncode, 0)
        text = (self.mem / "alpha.md").read_text(encoding="utf-8")
        self.assertIn("verified: " + date.today().isoformat(), text)
        self.assertNotIn("2020-01-01", text)


if __name__ == "__main__":
    unittest.main()
