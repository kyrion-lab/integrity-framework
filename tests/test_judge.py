#!/usr/bin/env python3
"""Tests for core/judge/integrity-judge, end to end, with a FAKE codex on PATH.

The fake codex records its argv and stdin, then answers what FAKE_ANSWER says
(or sleeps, or fails). PATH holds only the fake, git and python3, so the real
codex of the machine is never reached. Zero network.

JUDGE_UNDER_TEST points the suite at a copy of the tool (red controls): with
"read-only" removed from the copy, test_sandbox_read_only_is_passed must fail.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JUDGE = Path(os.environ.get("JUDGE_UNDER_TEST") or ROOT / "core" / "judge" / "integrity-judge")
TOO_BIG = 409601  # the 400 KB cap, plus one byte

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
argv = sys.argv[1:]
d = os.environ["FAKE_DIR"]
json.dump(argv, open(os.path.join(d, "argv.json"), "w"))
open(os.path.join(d, "stdin.txt"), "w").write(sys.stdin.read())
mode = os.environ.get("FAKE_MODE", "")
if mode == "sleep":
    time.sleep(30)
answer = os.environ.get("FAKE_ANSWER", "")
if "--output-last-message" in argv:
    open(argv[argv.index("--output-last-message") + 1], "w").write(answer)
else:
    sys.stdout.write(answer)
if mode == "fail":  # the answer is written first: a VERDICT=OK from a failed codex must still not pass
    print("boom", file=sys.stderr)
    sys.exit(7)
'''


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="judge-test-"))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for tool in ("git", "python3"):
            os.symlink(shutil.which(tool), self.bin / tool)
        fake = self.bin / "codex"
        fake.write_text(FAKE)
        fake.chmod(0o755)
        self.jdir = self.tmp / "journal"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        git = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        (self.repo / "a.py").write_text("print('hello')\n")
        subprocess.run(git + ["add", "a.py"], check=True)
        subprocess.run(git + ["commit", "-qm", "first"], check=True)
        (self.repo / "a.py").write_text("print('hello, world')\n")
        subprocess.run(git + ["commit", "-qam", "second"], check=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_judge(self, *args, answer="", mode="", timeout=None):
        env = {"PATH": str(self.bin), "HOME": str(self.tmp), "FAKE_DIR": str(self.tmp),
               "FAKE_ANSWER": answer, "FAKE_MODE": mode, "INTEGRITY_JUDGE_DIR": str(self.jdir)}
        if timeout:
            env["INTEGRITY_JUDGE_TIMEOUT"] = str(timeout)
        return subprocess.run([sys.executable, str(JUDGE), *args, "--repo", str(self.repo)],
                              capture_output=True, text=True, env=env, timeout=60)

    def journal_text(self):
        files = [p for p in self.jdir.iterdir() if p.is_file()]
        self.assertEqual(len(files), 1, files)
        return files[0].read_text()

    def journal(self):
        return [json.loads(l) for l in self.journal_text().splitlines()]

    def argv(self):
        return json.loads((self.tmp / "argv.json").read_text())

    def test_ok_gives_rc_0(self):
        r = self.run_judge("HEAD", answer="Nothing wrong.\nVERDICT=OK\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("VERDICT=OK", r.stdout)
        self.assertEqual(self.journal()[-1]["verdict"], "OK")

    def test_defauts_3_gives_rc_1(self):
        r = self.run_judge("HEAD", answer="1. a\n2. b\n3. c\nVERDICT=DEFAUTS 3\n")
        self.assertEqual(r.returncode, 1, r.stderr)
        line = self.journal()[-1]
        self.assertEqual((line["verdict"], line["defects"], line["rc"]), ("DEFAUTS", 3, 1))

    def test_no_verdict_line_is_unreadable_rc_3(self):
        r = self.run_judge("HEAD", answer="Looks fine to me.\n")
        self.assertEqual(r.returncode, 3)
        self.assertIsNone(self.journal()[-1]["verdict"])

    def test_verdict_not_on_last_line_is_unreadable(self):
        r = self.run_judge("HEAD", answer="VERDICT=OK\nbut actually one more thing\n")
        self.assertEqual(r.returncode, 3)

    def test_ok_under_numbered_defects_is_unreadable(self):
        r = self.run_judge("HEAD", answer="1. a real defect\nVERDICT=OK\n")
        self.assertEqual(r.returncode, 3)

    def test_unreadable_file_refused_rc_2(self):
        locked = self.tmp / "locked.txt"
        locked.write_text("secret work\n")
        locked.chmod(0)
        if os.access(locked, os.R_OK):
            self.skipTest("running as root: a mode-0 file stays readable")
        self.assertEqual(self.run_judge(str(locked), answer="VERDICT=OK\n").returncode, 2)

    def test_unbalanced_backtick_verdict_is_unreadable(self):
        self.assertEqual(self.run_judge("HEAD", answer="`VERDICT=OK\n").returncode, 3)

    def test_option_shaped_target_refused_rc_2(self):
        env = {"PATH": str(self.bin), "HOME": str(self.tmp), "FAKE_DIR": str(self.tmp),
               "INTEGRITY_JUDGE_DIR": str(self.jdir)}
        r = subprocess.run([sys.executable, str(JUDGE), "--repo", str(self.repo), "--", "--grep=.."],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 2)
        self.assertIn("never starts with", r.stderr)
        self.assertFalse((self.tmp / "argv.json").exists(), "codex must not be launched")

    def test_codex_failure_is_rc_3_even_with_verdict(self):
        r = self.run_judge("HEAD", answer="VERDICT=OK\n", mode="fail")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.journal()[-1]["verdict"], "OK")  # the verdict was there; codex's rc decides

    def test_timeout_gives_rc_124(self):
        r = self.run_judge("HEAD", answer="VERDICT=OK\n", mode="sleep", timeout=1)
        self.assertEqual(r.returncode, 124, r.stderr)
        self.assertEqual(self.journal()[-1]["rc"], 124)

    def test_matter_too_big_refused_rc_2(self):
        big = self.tmp / "big.txt"
        big.write_text("x".ljust(TOO_BIG, "x"))
        r = self.run_judge(str(big), answer="VERDICT=OK\n")
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.tmp / "argv.json").exists(), "codex must not be launched")

    def test_empty_matter_refused_rc_2(self):
        empty = self.tmp / "empty.txt"
        empty.write_text("  \n")
        self.assertEqual(self.run_judge(str(empty), answer="VERDICT=OK\n").returncode, 2)

    def test_unknown_target_refused_rc_2(self):
        self.assertEqual(self.run_judge("no-such-ref", answer="VERDICT=OK\n").returncode, 2)

    def test_codex_absent_rc_2_with_install_help(self):
        (self.bin / "codex").unlink()
        r = self.run_judge("HEAD", answer="VERDICT=OK\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("codex login", r.stderr)
        self.assertIn("npm install -g @openai/codex", r.stderr)

    def test_secret_masked_in_journal(self):
        secret = "sk-ABCDEFGHIJKLMNOP1234567890"
        r = self.run_judge("HEAD", "--critere", "token %s must not leak" % secret, answer="VERDICT=OK\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        raw = self.journal_text()
        self.assertNotIn(secret, raw)
        self.assertIn("«secret»", raw)

    def test_sandbox_read_only_is_passed(self):
        self.run_judge("HEAD", answer="VERDICT=OK\n")
        argv = self.argv()
        self.assertIn("--sandbox", argv)
        self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
        self.assertIn("--ephemeral", argv)

    def test_commit_matter_on_stdin_and_sha_journaled(self):
        self.run_judge("HEAD", answer="VERDICT=OK\n")
        self.assertIn("hello, world", (self.tmp / "stdin.txt").read_text())
        sha = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "HEAD"],
                             capture_output=True, text=True).stdout.strip()
        self.assertEqual(self.journal()[-1]["commit"], sha)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    def test_range_matter_holds_two_commits_and_the_merge_diff(self):
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "-b", "side")
        (self.repo / "b.py").write_text("print('side-only')\n")
        self.git("add", "b.py")
        self.git("commit", "-qm", "side commit")
        self.git("checkout", "-q", "-")
        self.git("merge", "--no-ff", "--no-commit", "side")
        (self.repo / "c.py").write_text("print('merge-only')\n")
        self.git("add", "c.py")
        self.git("commit", "-qm", "the merge")
        self.assertEqual(self.git("rev-list", "--count", base + "..HEAD"), "2")  # the side commit and the merge
        r = self.run_judge(base + "..HEAD", answer="VERDICT=OK\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        matter = (self.tmp / "stdin.txt").read_text()
        for needle in ("side commit", "the merge", "side-only", "merge-only"):
            self.assertIn(needle, matter)
        self.assertIsNone(self.journal()[-1]["commit"])

    def test_defauts_zero_or_count_mismatch_is_unreadable(self):
        self.assertEqual(self.run_judge("HEAD", answer="VERDICT=DEFAUTS 0\n").returncode, 3)
        self.assertEqual(self.run_judge("HEAD", answer="1. only one\nVERDICT=DEFAUTS 2\n").returncode, 3)

    def test_ok_under_item_without_space_is_unreadable(self):
        self.assertEqual(self.run_judge("HEAD", answer="1.A real defect\nVERDICT=OK\n").returncode, 3)

    def test_failed_codex_never_prints_verdict_ok_on_stdout(self):
        r = self.run_judge("HEAD", answer="VERDICT=OK\n", mode="fail")
        self.assertEqual(r.returncode, 3)
        self.assertNotIn("VERDICT=OK", r.stdout)

    def test_crlf_matter_is_measured_in_bytes(self):
        big = self.tmp / "crlf.txt"
        big.write_bytes(b"x" * 99 + b"\r\n" * 3000 + b"y" * 404000)  # 410099 bytes on disk (over the cap), 407099 once CRLF is folded
        r = self.run_judge(str(big), answer="VERDICT=OK\n")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_codex_not_executable_is_rc_3_without_trace(self):
        (self.bin / "codex").write_text("#!/no/such/interpreter\n")
        r = self.run_judge("HEAD", answer="VERDICT=OK\n")
        self.assertEqual(r.returncode, 3)
        self.assertNotIn("Traceback", r.stderr)

    def test_answer_path_masked_in_journal(self):
        secret = "sk-ABCDEFGHIJKLMNOP1234567890"
        self.jdir = self.tmp / secret
        self.run_judge("HEAD", answer="VERDICT=OK\n")
        self.assertNotIn(secret, (self.jdir / "jobs.jsonl").read_text())

    def test_red_control_refuses_when_mktemp_fails(self):
        rc = ROOT / "core" / "judge" / "red-control.sh"
        r = subprocess.run(["bash", str(rc)], capture_output=True, text=True, timeout=60,
                           env={"PATH": os.environ["PATH"], "TMPDIR": str(self.tmp / "absent")})
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_skill_range_example_quotes_its_placeholders(self):
        text = (ROOT / "core" / "judge" / "SKILL.md").read_text()
        for line in text.splitlines():
            if line.strip().startswith("integrity-judge") and "<" in line:
                self.assertNotRegex(line, r"(^|\s)<[^>]*>")  # a bare <x> is a shell redirection


if __name__ == "__main__":
    unittest.main()
