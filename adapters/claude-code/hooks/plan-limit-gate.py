#!/usr/bin/env python3
"""PreToolUse gate (Agent, Task): no new sub-agent when the plan's usage meter is near its limit.

WHY: running a subscription to 100 % leaves nothing for the operator's own interactive work or for the
harness's own repair. This gate keeps a reserve: when any usage bar reaches the stop percentage, a NEW
sub-agent is refused until the bar resets. Work in the session itself is not touched.

Claude Code does not hand plan usage to hooks, so this gate reads a small JSON file that YOUR OWN script
keeps fresh (cron, a statusline helper, anything). Contract:

    {"read_at": "2026-01-01T10:00:00+00:00",          # ISO-8601 with offset, or epoch seconds
     "bars": [{"name": "five_hour", "pct": 97.5},      # any names, pct = 0..100
              {"name": "seven_day", "pct": 40}]}

Env: HARNESS_USAGE_FILE        path of that file (default: <HARNESS_STATE_DIR or ~/.harness>/usage.json)
     HARNESS_PLAN_STOP_PCT     stop percentage, default 95
     HARNESS_USAGE_MAX_AGE     seconds after which a reading is stale, default 1800
Refused when any bar's pct >= the stop percentage and the reading is fresh. A missing, unreadable, malformed
or stale file never blocks (journaled `non-mesure`, a stale one says so on stderr): no proof, no refusal.
Disarm (one session): HARNESS_PLAN_LIMIT_GATE_DISABLE=1
"""
import json
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "core", "common"))
try:
    from _hook import gate_stat, STATE_DIR
except Exception:
    sys.exit(0)  # fail-open: a broken helper must never block the work

HOOK = "plan-limit"
DISABLE_ENV = "HARNESS_PLAN_LIMIT_GATE_DISABLE"
FUTURE_SKEW = 300  # seconds of clock skew tolerated before a reading dated in the future is ignored


def env_num(name, default):
    try:
        v = float(os.environ.get(name, "").strip())
        return v if v > 0 else default
    except ValueError:
        return default


def read_time(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return datetime.fromisoformat(str(v)).timestamp()


def main():
    try:
        e = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(e, dict) or e.get("tool_name") not in ("Agent", "Task"):
        return 0
    if os.environ.get(DISABLE_ENV) == "1":
        gate_stat(HOOK, "skip-disabled")
        return 0
    stop = env_num("HARNESS_PLAN_STOP_PCT", 95.0)
    path = os.environ.get("HARNESS_USAGE_FILE") or os.path.join(STATE_DIR, "usage.json")
    try:
        data = json.load(open(path, encoding="utf-8"))
        read_at = read_time(data["read_at"])
        bars = [(str(b.get("name") or "?"), float(b["pct"])) for b in data["bars"]]
    except Exception:
        gate_stat(HOOK, "non-mesure", reason="unreadable")
        return 0
    age = time.time() - read_at
    if any(not 0 <= p <= 100 for _, p in bars):  # also false for nan
        gate_stat(HOOK, "non-mesure", reason="malformed")
        return 0
    if age < -FUTURE_SKEW:
        gate_stat(HOOK, "non-mesure", reason="future")
        return 0
    if age > env_num("HARNESS_USAGE_MAX_AGE", 1800.0):
        gate_stat(HOOK, "non-mesure", reason="stale", age_min=int(age // 60))
        print("[plan-limit-gate] usage reading is %d min old: new sub-agent let through" % (age // 60), file=sys.stderr)
        return 0
    full = ["%s %g%%" % (n, p) for n, p in bars if p >= stop]
    if not full:
        gate_stat(HOOK, "pass")
        return 0
    gate_stat(HOOK, "block", bars=", ".join(full))
    print("BLOCKED by plan-limit-gate: usage is at or above the %g%% stop line (%s), so no new sub-agent starts: "
          "the last %g%% is kept for your own work and for repair. Instead: do the work in this session without "
          "launching agents, or wait for the bar to reset (the reading in %s refreshes itself). Way out for the "
          "operator: raise HARNESS_PLAN_STOP_PCT, or set %s=1 for one session."
          % (stop, ", ".join(full), 100 - stop, path, DISABLE_ENV), file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)  # a broken gate never blocks the work
