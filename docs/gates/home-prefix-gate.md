# home-prefix-gate

PreToolUse gate on `Bash`. **Observe mode by default**: a hit exits 0 and is
journaled `observe` with the command. Block mode (exit 2) is opt-in with
`HARNESS_HOME_PREFIX_GATE_BLOCK=1`. Fail-open everywhere, every execution
logs one line to the gate-stats journal (`pass`, `observe`, `block`,
`fail-open`, `skip-disabled`, `skip-not-bash`).

## Why observe by default (measured)

The premise below was measured on an earlier Claude Code version. Re-measured
on **Claude Code 2.1.316** (a headless `claude -p` probe with this gate
disarmed): `HOME=/tmp/probe python3 -c 'print("PROBE")'` returned `PROBE`, and
the program ran (the file it writes was on disk). On that version the output
comes back, so a hard block would only cost legitimate work. The gate keeps
watching (the `observe` lines show how often the construct is used) and blocks
only where you turn block mode on, on a host where you measured the capture
breaking.

## What it catches

Any Bash command whose head is a `HOME=` assignment, in all its prefix forms:

- `HOME=/x cmd`
- `env HOME=/x cmd`, `env -i HOME=/x cmd`
- `export HOME=/x`
- `FOO=1 HOME=/x cmd` (assignment chain)
- any later segment after `&&`, `|`, `;`, `(`…: `echo ok && HOME=/x cmd`

It does NOT catch `HOME=` appearing as data: `grep HOME= file`,
`sed 's|HOME=/a|HOME=/b|' f` (quotes are respected via `shlex`, not a naive
regex split), or near-miss variable names like `HOMEBREW_PREFIX=`.

The original premise (earlier version): inside the agent's Bash tool,
reassigning `HOME` broke the tool's own output capture (which relied on
artifacts under `$HOME`, including the shell snapshot re-sourced on every
command). The command ran, but its output came back EMPTY with exit 0. Where
that still holds, the construct never works, so block mode costs zero
legitimate usage.

## Founding incident

During a production debugging session, an agent measured a supposedly broken
gate with `env HOME=<other-home> python3 …`. The command returned no output
and exit 0 — silently and reproducibly — so it looked exactly like a real
measurement. The agent concluded twice in a row that a healthy gate "was not
blocking" and was about to patch code that worked perfectly (later verified
4/4 with the proper method). The dangerous part is not the failure, it is the
false result that wears the clothes of a measurement.

## Legitimate exception path

- To test something under a different `HOME`: write a script that runs the
  trial and writes its verdict to a file on disk, launch it, then read the
  file. The result no longer crosses the broken capture path.
- To read a process's environment (names only, which environ-names-gate lets through): `tr '\0' '\n' < /proc/<pid>/environ | cut -d= -f1`.
- Session kill-switch (deliberate, logged as `skip-disabled`):
  `HARNESS_HOME_PREFIX_GATE_DISABLE=1`.

## Known limits

- The premise depends on the host version: it held on an earlier Claude Code,
  it was measured false on 2.1.316. Re-measure after an upgrade before turning
  block mode on (a script that writes its verdict to a file, then read it).
- An unparsable command (unclosed quote) is never caught (fail-open).
- `HOME` changed inside a child script (`bash foo.sh` that exports it) is not
  seen: the gate reads the command line only.
