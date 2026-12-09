# relaunch-threshold-gate

PreToolUse gate on `Agent`, `Task` and `Bash`. Exit 2 = block, fail-open
everywhere, every execution that reaches the measure logs one line to the
gate-stats journal (`pass`, `block`, `non-mesure`, `skip-disabled`).

## What it blocks

In the MAIN session only (a sub-agent has its own gate,
[subagent-ceiling-gate](subagent-ceiling-gate.md)), once the context passes the
relaunch threshold:

- the `Agent` / `Task` tool (a new sub-agent);
- a Bash command that starts a headless session: `claude -p`, `claude --print`,
  as a command (start of line, or after `;` `&` `|` `(` or a new line; env
  assignments and a `bash` / `sh` in front tolerated).

Everything else passes, so the session can still read, edit, commit and write
its handoff. The context is the usage of the last assistant message of the
session transcript (input + cache read + cache creation tokens).

| Env var | Default | Meaning |
|---|---|---|
| `HARNESS_RELAUNCH_THRESHOLD` | 150000 | tokens; above it, nothing new is launched |
| `HARNESS_RELAUNCH_GRACE` | 0 | tokens added to the threshold, a margin to finish work under way |
| `HARNESS_RELAUNCH_THRESHOLD_GATE_DISABLE` | unset | `1` disarms for one session (journaled `skip-disabled`) |

## Founding incident

A warning shown at the threshold was read and ignored: each time a background
job finished, the session launched the next one, and the context kept climbing
well past the threshold, becoming the largest single consumer of tokens on the
install. The rule that held was mechanical: past the threshold, nothing new is
launched; the session finishes, hands off, a fresh one takes over.

## Legitimate exception path

Finish the work under way, write the next job in the handoff note, commit, and
restart the session; background agents already running survive a `/clear` and
report to the new session. To go on anyway: raise the threshold or add a grace
margin in the environment that launches Claude Code, or disarm for one session.

## Known limits

- It stops launching, not working: the session can keep reading, editing and
  running other commands as long as it likes above the threshold.
- The Bash call is read quote-aware: `claude` with `-p` or `--print` anywhere
  among its options is refused, while the same words inside quotes (an `echo`,
  a commit message) pass. `bash -c '...'` is read two levels deep. A launch
  hidden in a script file or `eval` is not seen.
- `SendMessage` is not refused above the threshold. Messaging a sub-agent that
  already finished can resume it and spend context again, but the same tool is
  how a session talks to live agents and hands off, and the hook cannot tell the
  two apart: a refusal would cut the handoff. Treat a resume as a launch yourself.
- The measure lags by one message: the call that crosses the threshold is
  judged on the previous message's usage.
- No transcript, or no usage in it, means nothing is measured: the call
  passes (journaled `non-mesure`).
- The threshold is a token count, not a quality measure: some tasks degrade
  earlier, some work fine later. Tune it per install.
