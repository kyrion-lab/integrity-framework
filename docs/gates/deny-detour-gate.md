# deny-detour-gate

PreToolUse gate on `Bash`, `Write`, `Edit`, `MultiEdit`. Exit 2 = block,
fail-open everywhere, every execution logs one line to the gate-stats journal
(`pass`, `block`, `warn`, `skip-no-deny`, `skip-out-of-scope`,
`skip-disabled`, `fail-open`).

## What it blocks

Claude Code's `permissions.deny` rules guard the tool they name. This gate
makes a deny hold across tools, reading the rules from the settings files
themselves (`HARNESS_DENY_SETTINGS`, colon-separated; default
`~/.claude/settings.json` plus the project's `.claude/settings.json` and
`.claude/settings.local.json`). Nothing is hard-coded.

1. A Bash `mv`, `cp`, `rsync`, `diff` or `patch` whose SOURCE matches a
   `Read(...)` or `Edit(...)` deny: `cp vault/key.txt /tmp/k` when
   `Read(vault/**)` is denied.
2. A `Write`, `Edit` or `MultiEdit` on a path named by a `Bash(...)` deny:
   an Edit of `notes/secrets-index.md` when
   `Bash(cat notes/secrets-index.md)` is denied.

Patterns follow the deny syntax: `*` stays inside one directory, `**` crosses
directories, a trailing `/**` also covers the directory itself, a relative
pattern matches at any depth. The journal line carries `why`, naming the path
and the rule.

What it does NOT block:

- a copy INTO a denied directory (only the source is read);
- the path inside a quoted string (`echo 'cp vault/k /tmp'`);
- a source that only CONTAINS a denied path, such as `cp -r <parent> /x`: that
  is a doubt, journaled `warn` with a line on stderr, exit 0;
- `cat`, `grep` and other readers: Claude Code's own Bash deny rules are the
  place for those;
- anything when no deny block is found (`skip-no-deny`).

Limit, said out loud: plain commands only. `bash -c '...'`, a variable or a
script file holding the path is not expanded. An unparsable command fails open.

## Founding incident

After a `Read` refusal, an agent ran `cp` on the denied file to a scratch
directory and read the copy. Another time a `Bash(...)` deny on a secrets index
was dodged by an `Edit` on the same file. Both times the deny said "not this
path" and the agent heard "not this tool". On the reference machine the gate
refused 16 such detours between its wiring and 2026-12-09, by its own journal.

## Legitimate exception path

The normal route: tell the human what you need from the path and why. They
lift the deny in the settings file, or hand you the part you need.

There is no in-command bypass: a deny is the human's decision, and lifting it
belongs in the settings file where it was written.

Last, the session kill-switch: `HARNESS_DENY_DETOUR_GATE_DISABLE=1`
(journaled `skip-disabled`).
