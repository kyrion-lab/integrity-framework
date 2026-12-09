#!/usr/bin/env python3
"""PreToolUse gate (Agent, Task, Bash): past the relaunch threshold, the main session starts nothing new.

WHY: a long main session gets expensive and worse at the same time. A warning in the prompt is read and
ignored: at each finished background job the session launched another one and the context kept climbing.
The rule that holds: past the threshold, no new work is LAUNCHED (a sub-agent, a headless `claude -p`);
the session finishes what is under way, writes its handoff, commits, and a fresh session takes over.
Background agents already running survive a /clear and report to the new session.

Who is targeted: the MAIN session (no `agent_id` in the payload; a sub-agent has its own gate,
subagent-ceiling-gate). Its context is the usage of the last assistant message of its transcript
(input + cache read + cache creation tokens).

Refused above the threshold: the Agent / Task tool, and a Bash command that starts a headless session
(`claude` with `-p` or `--print` among its options, as a command, after `;` `&` `|` or a new line, env
assignments and bash/sh in front tolerated; text inside quotes is not a command). Every other tool and command passes, so the session can still read, commit
and write the handoff.

Env: HARNESS_RELAUNCH_THRESHOLD, tokens, default 150000.
     HARNESS_RELAUNCH_GRACE, tokens added to the threshold, default 0 (a margin to finish work in progress).
Disarm (one session): HARNESS_RELAUNCH_THRESHOLD_GATE_DISABLE=1
Fail-open: unreadable input, no transcript, no usage: exit 0 (journaled `non-mesure`).
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "core", "common"))
try:
    from _hook import gate_stat
    from _context import context_of, simple_commands
except Exception:
    sys.exit(0)  # fail-open: a broken helper must never block the work

HOOK = "relaunch-threshold"
DISABLE_ENV = "HARNESS_RELAUNCH_THRESHOLD_GATE_DISABLE"
DEFAULT_THRESHOLD = 150_000
ASSIGN = re.compile(r"\w+=")


def is_headless(cmd, depth=0):
    """True when a simple command of `cmd` runs `claude` with -p / --print anywhere among its options.
    Quote-aware: text inside quotes is not a command. `bash -c '...'` is read one level deep."""
    for words in simple_commands(cmd) or ():
        while words and ASSIGN.match(words[0]):
            words = words[1:]
        if words and os.path.basename(words[0]) in ("bash", "sh") and depth < 2:
            if "-c" in words[1:-1] and is_headless(words[words.index("-c") + 1], depth + 1):
                return True
            words = words[1:]
        if words and os.path.basename(words[0]) == "claude" and any(w in ("-p", "--print") for w in words[1:]):
            return True
    return False


def env_int(name, default):
    try:
        v = int(os.environ.get(name, "").strip())
        return v if v >= 0 else default
    except ValueError:
        return default


def main():
    try:
        e = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(e, dict) or e.get("agent_id"):
        return 0
    tool = str(e.get("tool_name") or "")
    if tool in ("Agent", "Task"):
        pass
    elif tool == "Bash":
        cmd = (e.get("tool_input") or {}).get("command") if isinstance(e.get("tool_input"), dict) else None
        if not isinstance(cmd, str) or not is_headless(cmd):
            return 0
    else:
        return 0
    if os.environ.get(DISABLE_ENV) == "1":
        gate_stat(HOOK, "skip-disabled", tool=tool)
        return 0
    limit = env_int("HARNESS_RELAUNCH_THRESHOLD", DEFAULT_THRESHOLD) or DEFAULT_THRESHOLD
    limit += env_int("HARNESS_RELAUNCH_GRACE", 0)
    tp = str(e.get("transcript_path") or "")
    try:
        ctx = context_of(tp) if tp.endswith(".jsonl") else None
    except Exception:
        ctx = None
    if ctx is None:
        gate_stat(HOOK, "non-mesure", tool=tool)
        return 0
    if ctx <= limit:
        gate_stat(HOOK, "pass", context=ctx, tool=tool)
        return 0
    gate_stat(HOOK, "block", context=ctx, tool=tool)
    print("BLOCKED by relaunch-threshold-gate: the session context is %dk tokens, past the relaunch threshold "
          "%dk: nothing new is launched (%s). Why: past this size every call is slower, dearer and less reliable, "
          "and each finished job would only trigger another. Instead: finish what is under way, name the next "
          "job in your handoff note for the fresh session, commit, then restart the session (background agents "
          "survive a /clear and report to the new one). Way out for the operator: raise "
          "HARNESS_RELAUNCH_THRESHOLD (or add HARNESS_RELAUNCH_GRACE), or set %s=1 for one session."
          % (ctx // 1000, limit // 1000, "sub-agent" if tool in ("Agent", "Task") else "headless claude", DISABLE_ENV),
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)  # a broken gate never blocks the work
