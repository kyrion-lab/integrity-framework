#!/usr/bin/env bash
# Red control for tests/test_judge.py: a copy of integrity-judge with "read-only" removed
# from the codex command must turn test_sandbox_read_only_is_passed red. Exit 0 = the test caught it.
set -u
here="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)" || { echo "red control: mktemp failed" >&2; exit 2; }
[ -n "$tmp" ] || exit 2
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/judge"
ln -s "$here/../common" "$tmp/common"
sed 's/^SANDBOX = "read-only"$/SANDBOX = "workspace-write"/' "$here/integrity-judge" > "$tmp/judge/integrity-judge"
if cmp -s "$here/integrity-judge" "$tmp/judge/integrity-judge"; then
    echo "red control: the mutation did not apply" >&2; exit 2
fi
out="$(JUDGE_UNDER_TEST="$tmp/judge/integrity-judge" PYTHONPATH="$here/../../tests" python3 -m unittest -q \
        "test_judge.JudgeTest.test_sandbox_read_only_is_passed" 2>&1)"
echo "$out"
# red only counts when the read-only assertion itself failed (an import error is not a catch)
if ! grep -q "AssertionError: 'workspace-write' != 'read-only'" <<<"$out"; then
    echo "red control: FAILED, the read-only assertion did not fail" >&2; exit 1
fi
echo "red control: OK, the suite turned red without read-only"
