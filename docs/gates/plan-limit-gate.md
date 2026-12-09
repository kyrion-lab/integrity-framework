# plan-limit-gate

PreToolUse gate on `Agent` and `Task`. Exit 2 = block, fail-open everywhere,
every execution that reaches the reading logs one line to the gate-stats journal
(`pass`, `block`, `non-mesure`, `skip-disabled`).

## What it blocks

A NEW sub-agent, when any usage bar of the plan has reached the stop percentage
(default 95). Work in the session itself is not touched: the point is to keep a
reserve for the operator's own interactive work and for repair.

Claude Code does not hand plan usage to hooks, so the gate reads a small JSON
file that your own script keeps fresh (cron, a status-line helper, anything):

```json
{"read_at": "2026-01-01T10:00:00+00:00",
 "bars": [{"name": "five_hour", "pct": 97.5}, {"name": "seven_day", "pct": 40}]}
```

`read_at` is ISO-8601 with an offset, or epoch seconds; `pct` is 0 to 100;
bar names are free.

| Env var | Default | Meaning |
|---|---|---|
| `HARNESS_USAGE_FILE` | `<HARNESS_STATE_DIR or ~/.harness>/usage.json` | the file above |
| `HARNESS_PLAN_STOP_PCT` | 95 | stop line, percent |
| `HARNESS_USAGE_MAX_AGE` | 1800 | seconds after which a reading is stale |
| `HARNESS_PLAN_LIMIT_GATE_DISABLE` | unset | `1` disarms for one session (journaled `skip-disabled`) |

## Founding incident

An install ran its subscription to the very end of the window: the operator's
own interactive session, and the repair of the harness itself, then had nothing
left to run on. Keeping the last few percent became a rule, and a rule needs a
process with an exit code, not a sentence in a prompt.

## Legitimate exception path

Do the work in the session without launching agents, or wait for the bar to
reset. To go on anyway: raise `HARNESS_PLAN_STOP_PCT`, or disarm for one session.

## Known limits

- Without a reading there is no gate: no file, an unreadable or malformed file,
  or one older than `HARNESS_USAGE_MAX_AGE` lets the sub-agent through (a stale
  one says so on stderr). No proof, no refusal. Writing and refreshing that file
  is your job; this repository ships no collector, because the usage figures
  come from your own account.
- It stops new sub-agents only. A session that keeps working on its own, or a
  headless `claude -p` started from Bash, is not refused here (see
  [relaunch-threshold-gate](relaunch-threshold-gate.md) for the latter).
- Sub-agents already running keep running; there is no kill.
- The percentage is whatever your script writes: if it is wrong, the gate is
  wrong with it. A value outside 0..100 (or not a number) makes the whole
  reading malformed and is ignored; so is a reading dated more than five
  minutes in the future (journaled `non-mesure`, reason `malformed` / `future`).
