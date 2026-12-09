# subagent-ceiling-gate

PreToolUse gate on every tool. Exit 2 = block, fail-open everywhere, every
execution that gets past the first checks logs one line to the gate-stats
journal (`pass-soft`, `pass-hard`, `block-soft`, `block-hard`, `non-mesure`,
`skip-disabled`).

## What it does

A sub-agent has no budget of its own, and every tool call it makes re-reads its
whole context. This gate measures that context and, past a ceiling, stops the
sub-agent from starting anything new so that it commits and hands back instead
of drifting.

It targets the sub-agent only. Claude Code puts `agent_id` in the hook payload
inside a sub-agent and not in the main session; without it the gate exits 0
before reading anything. The sub-agent's transcript is
`<session transcript minus .jsonl>/subagents/agent-<agent_id>.jsonl`; its
context is the usage of the last assistant message (input + cache read + cache
creation tokens).

| Step | Default | Env var | What passes |
|---|---|---|---|
| soft | 120000 | `HARNESS_SUBAGENT_CEILING_SOFT` | `git add`, `git commit`, `git status/log/diff/show/rev-parse`, Write/Edit of a `.md` or `.txt` file, `SubagentHandback` |
| hard | 160000 | `HARNESS_SUBAGENT_CEILING_HARD` | `SubagentHandback` only |

The hard ceiling is never below the soft one. A refusal names the context
size, the ceiling, what still passes, and the way out.

## Founding incident

Measured on a real install: sub-agents read close to half of all tokens, and the
handful that ran past 200k carried about 40 % of the total, with peaks several
times that. Nothing stopped them. Asking a model to be brief did not change
it; a process with an exit code did.

## Legitimate exception path

The normal route: commit, write the report, call `SubagentHandback` with what is
done, what is left and the sha of the last commit; the parent re-launches the
rest in a fresh sub-agent. To work longer on purpose, raise the ceilings in the
environment that launches Claude Code, or set `HARNESS_SUBAGENT_CEILING_DISABLE=1`
for one session (journaled `skip-disabled`).

## Known limits

- It is a brake, not a wall: a sub-agent set on cheating can hide a commit or a
  write inside a script, and the gate reads only the shape of the Bash call.
- The context it measures includes the system prompt and tool definitions;
  there is no clean way to subtract them from the transcript.
- The first calls of a sub-agent fire before the first assistant line is
  written: nothing to measure yet, they pass.
- The soft-step git exception takes exactly one simple command, read
  quote-aware: `;` `&` `|` or a new line outside quotes means two commands and
  is refused; inside a quoted commit message they are text. A redirect, a
  backtick or a `$(...)` is refused too, except the quoted-delimiter heredoc
  `$(cat <<'EOF' ... EOF)` used for commit messages.
- `SubagentHandback` exists only where the host provides it (Claude Code auto
  mode, 2.1.271 and later). The hard-step refusal names it as conditional and
  tells the sub-agent to end its turn with a final reply otherwise; the gate
  cannot see the host's tool list.
- The `agent_id` field and the sub-agent transcript path are what the current
  Claude Code writes; if a version stops writing them, the gate becomes a
  no-op (journaled `non-mesure`), it does not block.
- It limits context size, not spend: a sub-agent can burn a lot below the
  ceiling.
