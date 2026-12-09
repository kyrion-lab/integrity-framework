#!/usr/bin/env python3
"""PreToolUse gate (all tools): a sub-agent whose context passes its ceiling stops starting new work.

WHY: sub-agents have no budget of their own. Measured on a real install, the few that ran past 200k tokens
carried a large share of the total spend, and every call made at that size re-reads the whole context. A model
told "be brief" does not stop; a process with an exit code does.

Who is targeted: the SUB-AGENT only. Claude Code puts `agent_id` in the hook payload inside a sub-agent and
not in the main session; without `agent_id` this gate exits 0 before reading anything. The sub-agent's own
transcript is <transcript_path minus .jsonl>/subagents/agent-<agent_id>.jsonl. Its current context is the
usage of the last assistant message: input + cache_read + cache_creation tokens.

Two steps (env, in tokens):
- soft ceiling HARNESS_SUBAGENT_CEILING_SOFT (default 120000): new work is refused. Still allowed: `git add`,
  `git commit`, short read-only git (status, log, diff, show, rev-parse), writing or editing a .md/.txt report,
  and the hand-back tool (SubagentHandback).
- hard ceiling HARNESS_SUBAGENT_CEILING_HARD (default 160000): everything is refused except the hand-back.
The hard ceiling never sits below the soft one.

This is a brake against drift, not a wall: a sub-agent set on cheating can hide a commit in a script.
Fail-open: unreadable input, no transcript, no usage in it: exit 0 and journal `non-mesure` / `fail-open`.
Disarm (one session): HARNESS_SUBAGENT_CEILING_DISABLE=1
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

HOOK = "subagent-ceiling"
DISABLE_ENV = "HARNESS_SUBAGENT_CEILING_DISABLE"
HANDBACK = ("SubagentHandback",)
GIT_OK = re.compile(r"^git(?:\s+-C\s+\S+)?\s+(?:add|commit|status|log|diff|show|rev-parse)(?:\s|$)")
HEREDOC = re.compile(r"\$\(cat <<'(\w+)'\n.*?\n\1\n\)", re.S)
REPORT_EXT = (".md", ".txt")


def env_int(name, default):
    try:
        v = int(os.environ.get(name, "").strip())
        return v if v > 0 else default
    except ValueError:
        return default


def allowed_at_soft(tool, tin):
    if tool in HANDBACK:
        return True
    if tool in ("Write", "Edit", "MultiEdit"):
        return str(tin.get("file_path") or "").lower().endswith(REPORT_EXT)
    if tool == "Bash":
        cmd = str(tin.get("command") or "").strip()
        # one simple git instruction: `git commit -m x && rm -rf y`, a second line, a redirect or a command
        # substitution is not a commit. Quote-aware: a newline or `;` inside a quoted commit message is text.
        # The one substitution kept: the quoted-delimiter heredoc `$(cat <<'EOF' ... EOF)` (inert text).
        cmd = HEREDOC.sub("X", cmd)
        cmds = simple_commands(cmd)
        return (bool(GIT_OK.match(cmd)) and cmds is not None and len(cmds) == 1
                and not re.search(r"[`<>]|\$\(", cmd))
    return False


def main():
    try:
        e = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(e, dict):
        return 0
    agent = e.get("agent_id")
    if not agent:
        return 0  # main session: never touched
    if os.environ.get(DISABLE_ENV) == "1":
        gate_stat(HOOK, "skip-disabled")
        return 0
    tp = str(e.get("transcript_path") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(agent)) or not tp.endswith(".jsonl"):
        gate_stat(HOOK, "non-mesure", reason="input")
        return 0
    path = os.path.join(tp[:-len(".jsonl")], "subagents", "agent-%s.jsonl" % agent)
    try:
        ctx = context_of(path)
    except Exception:
        gate_stat(HOOK, "non-mesure", reason="transcript")
        return 0
    if ctx is None:
        gate_stat(HOOK, "non-mesure", reason="no-usage")
        return 0
    soft = env_int("HARNESS_SUBAGENT_CEILING_SOFT", 120_000)
    hard = max(env_int("HARNESS_SUBAGENT_CEILING_HARD", 160_000), soft)
    if ctx < soft:
        return 0
    tool = str(e.get("tool_name") or "")
    tin = e.get("tool_input") if isinstance(e.get("tool_input"), dict) else {}
    step = "hard" if ctx >= hard else "soft"
    if tool in HANDBACK or (step == "soft" and allowed_at_soft(tool, tin)):
        gate_stat(HOOK, "pass-" + step, context=ctx, tool=tool)
        return 0
    gate_stat(HOOK, "block-" + step, context=ctx, tool=tool)
    k = ctx // 1000
    if step == "hard":
        print("BLOCKED by subagent-ceiling-gate: your context is %dk tokens (hard ceiling %dk). No tool passes "
              "except SubagentHandback({message: your account}), if your host provides it (Claude Code auto mode, "
              "2.1.271+). Call it now; if it is not in your tool list, stop calling tools and end your turn with a "
              "final reply: what is done, what is left, what is not committed. Way out for the operator: %s=1." % (k, hard // 1000, DISABLE_ENV),
              file=sys.stderr)
    else:
        print("BLOCKED by subagent-ceiling-gate: your context is %dk tokens (soft ceiling %dk). Start nothing new. "
              "Still allowed: git add, git commit, short read-only git, writing a .md/.txt report, and "
              "SubagentHandback({message: your account}). At %dk only SubagentHandback passes. Commit, then hand "
              "back: what is done, what is left, the sha of your last commit. Way out for the operator: "
              "HARNESS_SUBAGENT_CEILING_SOFT=<higher> or %s=1." % (k, soft // 1000, hard // 1000, DISABLE_ENV),
              file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)  # a broken gate never blocks the work
