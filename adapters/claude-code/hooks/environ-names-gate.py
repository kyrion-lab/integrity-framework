#!/usr/bin/env python3
"""PreToolUse gate on Bash: a read of /proc/<pid>/environ must be reduced to the variable NAMES.

WHY (production post-mortem): to answer "is this variable set in that process?", an agent ran
`tr '\\0' '\\n' < /proc/<pid>/environ`. The environment of a process holds secrets (API tokens,
host credentials): the whole list, values included, landed in the tool output, hence in the
transcript and the logs. Only the NAMES were needed.

Pass: the same pipeline reduces to names (`cut -d= -f1`, `sed 's/=.*//'`, `awk -F= '{print $1}'`,
`grep -o '^[^=]*'`, python `split('=')[0]`), or only counts / tests (`wc`, `grep -c`, `grep -q`), or
the command does not read the content (ls, stat, test, file).
Block (exit 2): any other read of an environ file. A `sed` that masks a single KEY is not a
reduction. A `tee` or a `>` redirect BEFORE the reducing stage keeps a full copy: block.
Doubt (unparsable command): warn through additionalContext, exit 0.

WORKAROUND to hand the agent: `tr '\\0' '\\n' < /proc/<pid>/environ | cut -d= -f1`.

Disarm (one session): HARNESS_ENVIRON_NAMES_GATE_DISABLE=1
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
    sys.exit(0)          # fail-open: a broken helper must never block the work

HOOK = "environ-names"
DISABLE_ENV = "HARNESS_ENVIRON_NAMES_GATE_DISABLE"

# no "<" in the pid part: the prose placeholder /proc/<pid>/environ names no process
ENVIRON = re.compile(r"/proc/[^\s'\"|;&<]*/environ\b")
SEPARATORS = {"&&", "||", ";", ";;", "&", "(", ")", "\n"}  # NOT "|": a pipe stays in the pipeline
REDUCERS = [
    re.compile(r"\bcut\b[^|]*-d\s*['\"]?=['\"]?\s*-f\s*1\b"),
    re.compile(r"\bcut\b[^|]*-f\s*1\b[^|]*-d\s*['\"]?=['\"]?"),
    re.compile(r"\bsed\b[^|]*['\"]s(.)=\.\*\$?\1\1"),  # s/=.*//
    re.compile(r"\bsed\b[^|]*['\"]s(.)\\\(\[\^=\]\*\\\)=\.\*\1\\1\1"),  # s/\([^=]*\)=.*/\1/
    re.compile(r"\bawk\b[^|]*-F\s*['\"]?=['\"]?[^|]*\{\s*print\s+\$1\s*\}"),
    re.compile(r"\bgrep\b[^|]*-o\w*\s+(['\"])\^\[\^=\]\*\1"),   # anchored and closed: only the NAMES
    re.compile(r"split\(b?['\"]=['\"][^)]*\)\[0\]"),
    re.compile(r"\|\s*(wc\b|grep\s+-\w*[cq]\w*\b)"),
]
# a copy before the reduction: tee, or an output redirect to anything but /dev/null or a fd (2>&1)
FD = re.compile(r"\d?>>?\s*/dev/null|\d?>_\d?|>&\d?")
NO_READ = re.compile(r"^\s*(ls|stat|test|\[|file)\b")


def pipelines(cmd):
    """Pipelines as strings, quotes respected. None if unparsable."""
    try:
        lex = shlex.shlex(cmd.replace(">&", ">_"), posix=False, punctuation_chars=";&|()")
        lex.wordchars += "$%@:,+{}[]!^<>"  # keep $PID, 2>&1, < as word chars
        toks = list(lex)
    except ValueError:
        return None
    out, cur = [], []
    for t in toks:
        if t in SEPARATORS:
            if cur:
                out.append(" ".join(cur))
                cur = []
        else:
            cur.append(t)
    if cur:
        out.append(" ".join(cur))
    return out


def stages(p):
    """Stages of one pipeline: split on | and |& outside quotes."""
    lex = shlex.shlex(p, posix=False, punctuation_chars="|&")
    lex.wordchars += "$%@:,+{}[]!^<>;()"
    out, cur = [], []
    for t in lex:
        if t in ("|", "|&"):
            out.append(cur)
            cur = []
        else:
            cur.append(t)
    out.append(cur)
    return out


def copies(toks):
    """tee, or an unquoted > redirect to anything but /dev/null or a fd."""
    bare = " ".join(t for t in toks if t[:1] not in "'\"")
    return "tee" in bare.split() or ">" in FD.sub("", bare)


def verdict(cmd):
    """'block', 'warn' or 'pass'."""
    if not ENVIRON.search(cmd):
        return "pass"
    pls = pipelines(cmd)
    if pls is None:
        return "warn"
    for p in pls:
        if not ENVIRON.search(p) or NO_READ.match(p):
            continue
        try:
            st = stages(p)
        except ValueError:
            return "warn"
        for i, s in enumerate(st):
            if any(r.search("| " + " ".join(s)) for r in REDUCERS):
                if any(copies(x) for x in st[:i]):
                    return "block"  # a copy before the reduction keeps the values
                break
        else:
            return "block"
    return "pass"


def main() -> int:
    if os.environ.get(DISABLE_ENV) == "1":
        gate_stat(HOOK, "skip-disabled")
        return 0
    try:
        payload = json.load(sys.stdin)
    except Exception:
        gate_stat(HOOK, "fail-open")
        return 0          # unreadable input: never block blindly
    if not isinstance(payload, dict):
        gate_stat(HOOK, "fail-open")
        return 0
    if payload.get("tool_name") != "Bash":
        gate_stat(HOOK, "skip-not-bash")
        return 0
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    v = verdict(cmd)
    if v == "pass":
        gate_stat(HOOK, "pass")
        return 0
    if v == "warn":
        gate_stat(HOOK, "warn", cmd=cmd[:120])
        text = ("WARNING (environ-names gate): this command touches /proc/*/environ and could not be "
                "parsed; show only the NAMES (| cut -d= -f1).")
        # stderr does not reach the model on exit 0: additionalContext does
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": text}}))
        return 0
    gate_stat(HOOK, "block", why="environ read not reduced to names", cmd=cmd[:120])
    sys.stderr.write(
        "BLOCKED (environ-names gate): this command prints the content of /proc/<pid>/environ.\n"
        "A process environment holds secrets (tokens, credentials); its values would land in the "
        "transcript and the logs. Masking one key with sed is not enough.\n"
        "Do this instead: reduce to the NAMES in the same command, before any tee or > redirect: "
        "`tr '\\0' '\\n' < /proc/<pid>/environ | cut -d= -f1` (or `| grep -c '^NAME='` to test one).\n"
        "Session kill-switch: %s=1\n" % DISABLE_ENV)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        try:
            gate_stat(HOOK, "fail-open")
        except Exception:
            pass
        sys.exit(0)       # fail-open: a broken gate never blocks the work
