# irreversible-git-gate

PreToolUse gate on `Bash`. Exit 2 = block, fail-open everywhere, every
execution logs one line to the gate-stats journal (`pass`, `block`,
`skip-disposable`, `skip-authorized`, `skip-disabled`, `skip-not-bash`,
`fail-open`).

## What it blocks

The git gestures that destroy history or uncommitted work for good:

- `git push` that rewrites or deletes a remote ref: `--force`, `-f` (alone or
  inside a short-flag cluster such as `-uf`), `--mirror`, `--delete`, `-d`,
  `--prune`, a `+ref` refspec, a `:ref` refspec;
- `git reset --hard`;
- `git clean` with `-f` / `--force` (unless it is also a dry run, `-n`);
- `git prune`, `git gc --prune=now|all`, `git reflog expire|delete`.

The command is split into shell instructions (quotes and heredocs respected),
leading `sudo` / `env` / `VAR=value` prefixes and git's own global options
(`-C`, `-c`, `--git-dir`) are skipped. The journal line carries `pattern`
(for example `git reset --hard`) and the command, cut at 120 characters.

What it does NOT block:

- every other git command, `git push --force-with-lease` (the safe form, and
  the one the message hands back), `git push --dry-run` and `-n` (even with
  `--force`: no remote ref changes), `git reset --soft|--mixed`, `git clean -n`,
  plain `git gc`;
- the text `git push --force` inside a quoted string (`echo`, a commit
  message): only a real git instruction counts;
- the local gestures (reset, clean, prune, gc, reflog) run inside a disposable
  directory, `HARNESS_DISPOSABLE_DIRS` (colon-separated, default `/tmp`),
  resolved from `git -C <dir>` or the session cwd. Journaled `skip-disposable`.
  A push is never exempt: it acts on a remote.

Limit, said out loud: a git call hidden inside `bash -c '...'`, `eval` or a
script file is not seen. An unparsable command fails open.

## Founding incident

An operator moved an agent to a mode where the vendor's permission classifier
no longer runs. That classifier had stopped real mistakes before (an agent
writing into another agent's configuration on a stale go-ahead). Hooks still
run when permission prompts are skipped, so the irreversible local gestures got
a deterministic wall of their own. Its refusals are counted in the gate-stats
journal of your own install.

## Legitimate exception path

The normal route: `git push --force-with-lease`; `git stash` or
`git branch backup-<date>` before a reset; `git clean -n` to list what would
go, then move it aside. Work in a disposable worktree under
`HARNESS_DISPOSABLE_DIRS` when you need to reset freely.

The sanctioned bypass: the human operator writes the tag into the command,
the same tag `destructive-command-gate` reads:

    git reset --hard origin/main  # [DESTRUCTIVE-AUTHORIZED reason=throw away the failed merge]

Journaled `skip-authorized`.

Last, the session kill-switch: `HARNESS_IRREVERSIBLE_GIT_GATE_DISABLE=1`
(journaled `skip-disabled`).
