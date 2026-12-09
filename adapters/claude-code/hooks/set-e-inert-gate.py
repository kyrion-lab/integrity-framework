#!/usr/bin/env python3
"""PreToolUse gate on Bash: blocks a command whose FIRST instruction is `set -e`.

WHY (measured): inside the agent's Bash tool, `set -e` stops nothing.

    set -e; false; echo AFTER        -> prints AFTER
    bash -ec 'false; echo AFTER'     -> stops, rc=1

A command like `set -euo pipefail; git checkout -b x; generate; git commit` goes on after the
failed checkout and commits on the wrong branch. It BELIEVES it is protected, which is what makes
it dangerous.

What is read: the Bash tool command only, and its FIRST instruction. A `set -e` inside a heredoc or a
real script (`bash <<'EOF'`, `bash script.sh`) works and is not blocked. A `set -e` that is not first
is journaled (`not-first`) without blocking, to measure what the rule lets through.

Bash tool output (Claude Code, 2026-12-09, the tool itself, not a local shell): running
`set -e; false; echo AFTER` printed `AFTER`.

Instead: chain with `&&`, or wrap in `bash -ec '...'` (or `bash -euo pipefail -c '...'`).

Re-check on every host update: replay `set -e; false; echo AFTER` in the real Bash tool. If it stops,
`set -e` works again and this gate must be disarmed (it would block valid commands).

Heredoc bodies are stripped before parsing (quoted text is not an instruction). Fail-open on
unreadable input or an unparsable command (journaled `unparsable`).

Disarm (one session): HARNESS_SET_E_INERT_GATE_DISABLE=1
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "core", "common"))
try:
    from _hook import gate_stat
except Exception:
    def gate_stat(*a, **k):
        pass

STEM = "set-e-inert"


def _heredoc_delim(cmd: str, j: int):
    """Delimiter word after `<<` / `<<-` at cmd[j:], quotes removed. '' if none."""
    while j < len(cmd) and cmd[j] in " \t":
        j += 1
    d = []
    while j < len(cmd) and cmd[j] not in " \t\r\n;|&()<>":
        c = cmd[j]
        if c in "'\"":
            k = cmd.find(c, j + 1)
            if k < 0:
                return "".join(d)
            d.append(cmd[j + 1:k])
            j = k + 1
        elif c == "\\" and j + 1 < len(cmd):
            d.append(cmd[j + 1])
            j += 2
        else:
            d.append(c)
            j += 1
    return "".join(d)


def _tokens(cmd: str):
    """Scan bash text: words and separators. Quotes, comments, line continuations and heredoc
    bodies are handled like bash. None if a quote is left open."""
    toks, word, inword, pending = [], [], False, []
    i, n = 0, len(cmd)

    def flush():
        nonlocal word, inword
        if inword:
            toks.append("".join(word))
        word, inword = [], False

    while i < n:
        c = cmd[i]
        if c in " \t\r":
            flush()
            i += 1
        elif c == "\n":
            flush()
            toks.append(("sep", "\n"))
            i += 1
            for delim, tabs in pending:             # bodies start on the next line
                while i < n:
                    j = cmd.find("\n", i)
                    line, i = (cmd[i:], n) if j < 0 else (cmd[i:j], j + 1)
                    if (line.lstrip("\t") if tabs else line) == delim:
                        break
            pending = []
        elif c == "\\":
            if i + 1 < n and cmd[i + 1] == "\n":
                i += 2                              # continuation: the word goes on
            elif i + 1 < n:
                word.append(cmd[i + 1]); inword = True; i += 2
            else:
                i += 1
        elif c == "'":
            k = cmd.find("'", i + 1)
            if k < 0:
                return None
            word.append(cmd[i + 1:k]); inword = True; i = k + 1
        elif c == '"':
            i += 1
            inword = True
            while True:
                if i >= n:
                    return None
                if cmd[i] == '"':
                    i += 1
                    break
                if cmd[i] == "\\" and i + 1 < n and cmd[i + 1] in '"\\$`\n':
                    if cmd[i + 1] != "\n":
                        word.append(cmd[i + 1])
                    i += 2
                else:
                    word.append(cmd[i]); i += 1
        elif c == "#" and not inword:
            while i < n and cmd[i] != "\n":
                i += 1
        elif c in ";|&()" and not (c == "&" and (cmd[i - 1:i] in (">", "<") or cmd[i + 1:i + 2] == ">")):
            flush()
            op = cmd[i:i + 2] if cmd[i:i + 2] in ("&&", "||", ";;") else c
            toks.append(("sep", op))
            i += len(op)
        elif cmd.startswith("<<<", i):
            word.append("<<<"); inword = True; i += 3
        elif cmd.startswith("<<", i):
            tabs = cmd.startswith("<<-", i)
            d = _heredoc_delim(cmd, i + (3 if tabs else 2))
            if d:
                pending.append((d, tabs))
            word.append("<<-" if tabs else "<<"); inword = True; i += 3 if tabs else 2
        else:
            word.append(c); inword = True; i += 1
    flush()
    return toks


def _bash_rejects(cmd: str) -> bool:
    """Grammar check by bash itself (`bash -n`, runs nothing). False if bash is unavailable."""
    try:
        r = subprocess.run(["bash", "-n"], input=cmd, capture_output=True, text=True, timeout=5)
    except Exception:
        return False
    return r.returncode != 0


def segments(cmd: str):
    """Shell instructions as lists of words, quotes respected. None if unparsable (open quote or
    a grammar error bash itself rejects). Not a full parser: `$((1<<2))` is read as a heredoc opener."""
    toks = _tokens(cmd)
    if toks is None or _bash_rejects(cmd):
        return None
    segs, cur = [], []
    for t in toks:
        if isinstance(t, tuple):
            if cur:
                segs.append(cur)
                cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


_ASSIGN = re.compile(r"[A-Za-z_]\w*\+?=")
_REDIR = re.compile(r"(\d*|&)(>>?|<)(&?)(.*)", re.S)


def _command_words(seg):
    """The instruction minus its leading assignments and redirections (they run before the command)."""
    i = 0
    while i < len(seg):
        w = seg[i]
        m = _REDIR.fullmatch(w)
        if _ASSIGN.match(w):
            i += 1
        elif m:
            i += 1 if m.group(4) else 2             # `> file` carries its target in the next word
        else:
            break
    return seg[i:]


def arms_errexit(seg) -> bool:
    """True if the instruction is `set` and leaves errexit on, options read like bash does: left to
    right, the last of -e / +e / -o errexit / +o errexit wins, the first non-option word ends them."""
    seg = _command_words(seg)
    if not seg or seg[0] != "set":
        return False
    args, on, i = seg[1:], False, 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--" or len(a) < 2 or a[0] not in "-+":
            break
        for ch in a[1:]:
            if ch == "e":
                on = a[0] == "-"
            elif ch == "o":
                if i < len(args):
                    if args[i] == "errexit":
                        on = a[0] == "-"
                    i += 1
    return on


def verdict(cmd: str) -> str:
    """'first' (block), 'not-first' (journaled), 'unparsable' (journaled, fail-open), or ''."""
    segs = segments(cmd)
    if segs is None:
        return "unparsable"
    if not segs:
        return ""
    if arms_errexit(segs[0]):
        return "first"
    if any(arms_errexit(s) for s in segs[1:]):
        return "not-first"
    return ""


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = None
    if not isinstance(data, dict):
        gate_stat(STEM, "fail-open")
        return 0
    if data.get("tool_name") != "Bash":
        return 0
    if os.environ.get("HARNESS_SET_E_INERT_GATE_DISABLE") == "1":
        gate_stat(STEM, "skip-disabled")
        return 0
    ti = data.get("tool_input")
    cmd = ti.get("command") if isinstance(ti, dict) else None
    if not isinstance(cmd, str):
        gate_stat(STEM, "fail-open")
        return 0
    v = verdict(cmd)
    if v == "":
        gate_stat(STEM, "pass")
        return 0
    if v in ("unparsable", "not-first"):
        gate_stat(STEM, v, cmd=cmd[:120])
        return 0
    gate_stat(STEM, "block", why="set -e first, inert in the Bash tool", cmd=cmd[:120])
    sys.stderr.write(
        "BLOCKED (set-e-inert-gate): in the Bash tool, `set -e` stops nothing "
        "(`set -e; false; echo AFTER` prints AFTER). Your command would go on after a failure while "
        "believing it is protected. Chain the steps with `&&`, or wrap them: bash -euo pipefail -c '...'.\n"
        "Session kill-switch: HARNESS_SET_E_INERT_GATE_DISABLE=1\n"
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
