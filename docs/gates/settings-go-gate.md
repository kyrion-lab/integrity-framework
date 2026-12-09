# settings-go-gate

PreToolUse gate on `Bash|Write|Edit|MultiEdit`. Exit 2 = block, fail-open
everywhere, every execution logs one line to the gate-stats journal (`pass`,
`block`, `skip-stamp`, `skip-disabled`, `skip-out-of-scope`, `fail-open`).

## What it blocks

Any write or edit landing on a protected settings file, through any of the
three edit tools:

- `<perimeter>/settings.json`
- `<perimeter>/settings.local.json`
- `<perimeter>/<name>-settings.json`

The perimeter is `HARNESS_PROTECTED_SETTINGS` (colon-separated, default
`~/.claude/settings.json`). Each entry is either a FILE -- protected as
itself, and its directory joins the settings-family scan above -- or a
DIRECTORY, when the entry ends with `/` or names an existing directory, whose
settings family is protected. Example:
`HARNESS_PROTECTED_SETTINGS=~/.claude/settings.json:~/.config/agent/`.

Zero false positives outside that perimeter, by construction:

- `~/projects/some-app/settings.json` -- same name, ordinary file, untouched
- `<perimeter>/hooks/guard.py`, `<perimeter>/agents/reviewer.md` -- only the
  settings family is standing configuration
- `Read` and every other tool -- out of scope, journaled and allowed
- `cat`, `grep`, `jq` on a settings file, or a shell write to any other file -- read-only or elsewhere, `pass`

A relative `file_path` is resolved against the session cwd before matching:
the same file reached by a shorter name is the same file.

## The shell path (Bash)

A gate on the edit tools alone is dodged by `sed -i`, a redirection or a
`cp` onto the file. Folded in from a second post-mortem: an agent refused by
its permission prompt wrote the allow rule into its own settings file, then
did the refused gesture. So Bash commands are read too, and refused when they
WRITE a protected settings file:

- redirection: `>`, `>>`, `>|`, `&>`
- `tee`, `truncate`
- the destination (last operand) of `cp`, `mv`, `install`, `ln`, `rsync`
- in-place `sed -i` / `sed --in-place` / `perl -pi`
- a `*.json` path named next to an inline `python`, `node`, `perl` or `ruby`
  that writes (`open(..., 'w')`, `write_text`, `json.dump`, `writeFileSync`...)

Reads (`cat`, `grep`, `jq`, `cp <settings> <elsewhere>`) pass. A leading
`sudo`, `env`, `nohup`, `time` or `VAR=x` is skipped, and each command of a
pipeline or `&&` chain is examined. Limits: `$HOME` and other variables are
not expanded, a script file is not read, and a command that cannot be parsed
(unbalanced quote) fails open. The stamp and the kill-switch below apply to
the shell path unchanged.

## Founding incident

An agent decided a hook was worth wiring and edited the shared settings file
to add it. The intent was good and the hook was sound -- that is not the
point.

The vendor's built-in auto-mode classifier did stop it that day, which is
exactly what made the episode worth a gate. That classifier is not ours: it
does not bite in accept-edits mode, and it can be recalibrated at any time
without notice. Leaning on it means the protection exists until the day it
silently does not.

And the blast radius is not local. A settings file is read AT BOOT by every
pane on the machine: adding one line changes the STANDING behavior of every
future session, including the ones the agent that wrote it will never see.
An edit whose consequences outlive the session that made it is a call for
the human operator, not for the model.

## Legitimate exception path

- **Normal route -- ask first.** Say what you want to wire and why, in the
  session. The block message spells out the same three steps.
- **Sanctioned edit.** After an explicit human GO, refresh the stamp -- the
  same lock the hook-retire gate uses:

  ```sh
  touch "${HARNESS_SETTINGS_STAMP:-$HOME/.harness/settings-go.stamp}"
  ```

  then redo the edit. The window is 30 minutes and the pass-through is
  journaled as `skip-stamp` with the path, so a forged GO is visible after
  the fact. Writing the reason into the stamp file instead of an empty
  `touch` keeps that trace readable:
  `echo "go: wire the end-of-mission hook" > "$HARNESS_SETTINGS_STAMP"`.
- **Session kill-switch.** `HARNESS_SETTINGS_GO_GATE_DISABLE=1` lets a hit
  through and journals it as `skip-disabled`, so routing around the gate is
  visible after the fact rather than silent.

## Known limits

- The Bash detection is heuristic, not a shell interpreter. It reads the line
  as tokens and, for inline Python, as a syntax tree one call at a time.
- Known false refusal: `echo hello\ world '>' <settings>` is read as a
  redirection although the `>` is quoted (an escaped space makes the two
  tokenisations differ in length, so the quote is not recognised). Use the
  GO stamp described below if you hit it.
- A write disguised beyond the forms above can pass. The gate reduces the
  risk, it does not remove it.
