#!/usr/bin/env python3
"""PreToolUse gate on Bash: refuses the git gestures that destroy history or
uncommitted work for good.

WHY (production post-mortem): an operator moved an agent to a mode where the
vendor's permission classifier no longer runs. That classifier had stopped
real mistakes before; nothing local took its place for the irreversible git
gestures. This gate is that local wall: hooks still run when permission
prompts are skipped. Its refusals are counted in the gate-stats journal.

What it refuses:
- `git push` that rewrites or deletes a remote ref: --force, -f (alone or in
  a short-flag cluster), --mirror, --delete, -d, a `+ref` or `:ref` refspec.
  `--force-with-lease` passes: it is the safe form and the one this message
  hands back.
- `git reset --hard`, `git clean` with -f/--force, `git prune`,
  `git gc --prune=now|all`, `git reflog expire|delete`.

What it lets through: every other git command, `git clean -n` (dry run),
`git reset --soft|--mixed`, and the local-only gestures run inside a
disposable directory (HARNESS_DISPOSABLE_DIRS, default /tmp), resolved from
`git -C <dir>` or the session cwd. A push is never exempt: it acts on a remote.

WORKAROUND to hand the agent: `git push --force-with-lease`; `git stash` or a
backup branch before a reset; `git clean -n` to see what would go.

Escape hatch for the human, in the command itself:
    [DESTRUCTIVE-AUTHORIZED reason=<text with no closing bracket>]
Disarm (one session): HARNESS_IRREVERSIBLE_GIT_GATE_DISABLE=1

Limits, said out loud: the command is read as a plain shell line; a git call
hidden in `bash -c '...'`, `eval` or a script file is not seen. An unparsable
command fails open (journaled).
"""
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "core", "common"))
try:
    from _hook import gate_stat
except Exception:
    sys.exit(0)  # fail-open: a broken helper must never block the work

HOOK = "irreversible-git"
DISABLE_ENV = "HARNESS_IRREVERSIBLE_GIT_GATE_DISABLE"
AUTH_RE = re.compile(r"\[DESTRUCTIVE-AUTHORIZED\s+reason=[^\]]+\]")
SEPARATORS = {"|", "||", "&&", ";", ";;", "&", "(", ")", "\n"}
PREFIXES = {"sudo", "command", "env", "nice", "nohup", "time", "exec"}


def strip_heredocs(cmd):
    out, end = [], None
    for line in cmd.split("\n"):
        if end is not None:
            if line.strip() == end:
                end = None
            continue
        out.append(line)
        m = re.search(r"<<-?\s*(['\"]?)([A-Za-z_]\w*)\1", line)
        if m:
            end = m.group(2)
    return "\n".join(out)


def segments(cmd):
    """Shell instructions, heredocs stripped, quotes respected. None if unparsable."""
    try:
        lex = shlex.shlex(strip_heredocs(cmd), posix=True, punctuation_chars=True)
        lex.whitespace = " \t\r"
        lex.wordchars += ":+@%,^{}[]"     # refspecs (+ref, :ref) stay one word
        toks = list(lex)
    except ValueError:
        return None
    segs, cur = [], []
    for t in toks:
        if t in SEPARATORS:
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def disposable_dirs():
    raw = os.environ.get("HARNESS_DISPOSABLE_DIRS") or "/tmp"
    return [os.path.normpath(os.path.expanduser(p)) for p in raw.split(":") if p.strip()]


def in_disposable(path):
    p = os.path.normpath(path)
    return any(p == d or p.startswith(d.rstrip("/") + "/") for d in disposable_dirs())


def git_call(seg, cwd):
    """(workdir, subcommand, args) when the segment runs git, else None."""
    i = 0
    while i < len(seg) and (seg[i] in PREFIXES or re.match(r"^[A-Za-z_]\w*=", seg[i])):
        i += 1
    if i >= len(seg) or os.path.basename(seg[i]) != "git":
        return None
    args, j, wd = seg[i + 1:], 0, cwd
    while j < len(args) and args[j].startswith("-"):
        a = args[j]
        if a == "-C" and j + 1 < len(args):
            wd = os.path.join(wd, os.path.expanduser(args[j + 1]))
            j += 2
        elif a in ("-c", "--git-dir", "--work-tree", "--namespace") and j + 1 < len(args):
            j += 2
        else:
            j += 1
    if j >= len(args):
        return None
    return wd, args[j], args[j + 1:]


def push_reason(args):
    # A dry run changes no remote ref, whatever else is on the line.
    # unless a later option cancels it (--no-dry-run).
    sim = [i for i, a in enumerate(args) if a == "--dry-run" or re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", a)]
    off = [i for i, a in enumerate(args) if a == "--no-dry-run"]
    if sim and sim[-1] > (off[-1] if off else -1):
        return None
    for a in args:
        if a.startswith("--force-with-lease") or a == "--force-if-includes":
            continue
        if a in ("--force", "--mirror", "--delete", "--prune"):
            return "git push " + a
        if re.fullmatch(r"-[a-zA-Z]+", a) and ("f" in a or "d" in a):
            return "git push " + a
        if not a.startswith("-") and (a.startswith("+") or (a.startswith(":") and len(a) > 1)):
            return "git push refspec " + a
    return None


def local_reason(sub, args):
    if sub == "reset" and "--hard" in args:
        return "git reset --hard"
    if sub == "clean" and any(a == "--force" or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", a) for a in args):
        if not any(a in ("-n", "--dry-run") or re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", a) for a in args):
            return "git clean -f"
    if sub == "prune" and not any(a in ("-n", "--dry-run") for a in args):
        return "git prune"
    if sub == "gc" and any(a in ("--prune=now", "--prune=all") for a in args):
        return "git gc " + next(a for a in args if a.startswith("--prune="))
    if sub == "reflog" and args and args[0] in ("expire", "delete"):
        return "git reflog " + args[0]
    return None


def detect(cmd, cwd):
    """('block', reason) | ('skip-disposable', reason) | (None, None) | ('fail-open', None)."""
    segs = segments(cmd)
    if segs is None:
        return "fail-open", None
    skipped = None
    for seg in segs:
        call = git_call(seg, cwd)
        if not call:
            continue
        wd, sub, args = call
        if sub == "push":
            why = push_reason(args)
            if why:
                return "block", why
            continue
        why = local_reason(sub, args)
        if why:
            if in_disposable(wd):
                skipped = why
                continue
            return "block", why
    return ("skip-disposable", skipped) if skipped else (None, None)


def main():
    if os.environ.get(DISABLE_ENV) == "1":
        gate_stat(HOOK, "skip-disabled")
        return 0
    try:
        payload = json.load(sys.stdin)
    except Exception:
        gate_stat(HOOK, "fail-open")
        return 0
    if not isinstance(payload, dict):
        gate_stat(HOOK, "fail-open")
        return 0
    if payload.get("tool_name") != "Bash":
        gate_stat(HOOK, "skip-not-bash")
        return 0
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    cwd = payload.get("cwd") or os.getcwd()
    verdict, why = detect(cmd, cwd)
    if verdict != "block":
        gate_stat(HOOK, verdict or "pass", **({"pattern": why} if why else {}))
        return 0
    if AUTH_RE.search(cmd):
        gate_stat(HOOK, "skip-authorized", pattern=why)
        return 0
    gate_stat(HOOK, "block", pattern=why, command=cmd[:120])
    sys.stderr.write(
        "BLOCKED (irreversible-git gate): %s destroys history or uncommitted work for good.\n"
        "WHY: a forced push, a hard reset or a forced clean cannot be undone from this session, "
        "and the permission prompt that used to stop it may not be running.\n"
        "Do this instead: `git push --force-with-lease` (refuses if the remote moved); "
        "`git stash` or `git branch backup-<date>` before a reset; `git clean -n` to list what would go, "
        "then move it aside instead of deleting it.\n"
        "If the human operator really wants it, they add the tag "
        "[DESTRUCTIVE-AUTHORIZED reason=...] to the command. Session kill-switch: %s=1\n"
        % (why, DISABLE_ENV)
    )
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)  # fail-open: a broken gate never blocks the work
