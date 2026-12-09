#!/usr/bin/env python3
"""memory-neighbors-gate.py -- before a NEW memory note is written, hand the
agent the 3 existing notes closest to it, so it merges instead of duplicating.

PreToolUse on Write. Advisory only: it NEVER blocks (exit 0 always). The
advice goes out as `additionalContext`. Scope: a NEW `*.md` file inside a
directory named `memory`, excluding MEMORY.md and index-*.md. Overwriting an
existing note, or writing anywhere else, is not touched.

Fail-open: any internal error lets the write through, silently (journalled as
`fail-open`). Proximity is the share of common words (Jaccard, accents
ignored): see docs/gates/memory-neighbors-gate.md for what it cannot see.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, os.pardir, os.pardir, os.pardir)
sys.path.insert(0, os.path.join(ROOT, "core", "common"))
sys.path.insert(0, os.path.join(ROOT, "core", "memory"))
from _hook import gate_stat  # noqa: E402


def main():
    payload = json.loads(sys.stdin.read() or "{}")
    if payload.get("tool_name") != "Write":
        gate_stat("memory-neighbors", "skip-not-write")
        return
    path = (payload.get("tool_input") or {}).get("file_path") or ""
    name = os.path.basename(path)
    memdir = os.path.dirname(path)
    if (not name.endswith(".md") or name == "MEMORY.md" or name.startswith("index-")
            or os.path.basename(memdir) != "memory"):
        gate_stat("memory-neighbors", "skip-not-memory-note")
        return
    if os.path.exists(path):
        gate_stat("memory-neighbors", "skip-existing-note")
        return
    import memory_lint
    from pathlib import Path
    near = memory_lint.neighbors_of((payload["tool_input"].get("content") or ""),
                                    memory_lint.load(Path(memdir)))
    if not near:
        gate_stat("memory-neighbors", "pass-no-neighbor")
        return
    msg = ("[memory] new note: the 3 closest existing notes are " + ", ".join(n for _, n in near)
           + ". If one already says the same thing, enrich it (union of their `source:`) instead of "
           "creating a second one. If one says the opposite, link both and mark the conflict.")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": msg}},
                     ensure_ascii=False))
    gate_stat("memory-neighbors", "advise", n=len(near))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # an advisory that fails stays silent
        gate_stat("memory-neighbors", "fail-open", error=type(e).__name__)
    sys.exit(0)
