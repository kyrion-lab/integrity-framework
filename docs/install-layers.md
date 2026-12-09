# Install layers on Claude Code with install.sh

One script, at the root of the repository, installs the layers into Claude Code
(`~/.claude`): one layer at a time, or all of them in one line. A human or an agent
runs the same commands.

Requirements: Python 3.10 or newer (standard library only), bash, git, Claude Code.
Work from a git clone of this repository.

```
bash install.sh --list                      # the 20 layers and the units in each
bash install.sh shell-truth                 # one layer, by slug
bash install.sh 2                           # the same layer, by number
bash install.sh --all                       # every layer, in one line
bash install.sh --desinstaller shell-truth  # remove exactly what that layer added
bash install.sh --desinstaller --all        # remove every layer
```

## What a layer is

`layers.json` is the table: number, slug, title, and the units that make the layer.
A unit is one of `tools/publier-couche --list` (a gate hook, or a module such as
`judge` or `quarantine`). Each unit belongs to exactly one layer
(`tests/test_layers.py` checks it). The README's layer table is the same list
(`tests/test_readme.py` checks it).

On this version, 16 layers have units. Four have none yet: self-repair (it waits
for its proof), and three human gestures (human-approval, vault, restore). For
those, install.sh prints `not built yet, skipped` and goes on: it does not fail.
`--all` ends on one line that says it:
`16 installed, 4 not built yet: self-repair, human-approval, vault, restore`.
<!-- b140: mettre à jour à la fusion 18-19-20 -->

| # | Slug | Units |
|--:|:--|:--|
| 1 | `destructive-guard` | gate-destructive-command, gate-destructive-dry-run, gate-hook-retire, gate-settings-go, gate-irreversible-git, gate-deny-detour |
| 2 | `shell-truth` | gate-grep-quantifier, gate-set-e-inert, gate-pgrep-self, gate-home-prefix, gate-shell-false-success, gate-environ-names |
| 3 | `intent-lock` | gate-interlock |
| 4 | `promised-fix` | promised-fix, gate-claim-evidence |
| 5 | `shield` | shield, gate-response-length |
| 6 | `judge-lenses` | judge |
| 7 | `memory` | recall, gate-memory-verdict, memory-lint, gate-memory-neighbors |
| 8 | `quarantine` | quarantine |
| 9 | `airlock-warden` | gate-airlock, warden |
| 10 | `library-shield` | gate-install-supply |
| 11 | `subagent-canary` | subagent-canary |
| 12 | `skill-guard` | skill-guard |
| 13 | `scope-lock` | gate-scope-write, gate-workflow, gate-isolated-llm-measure |
| 14 | `token-budget` | gate-subagent-ceiling, gate-relaunch-threshold, gate-plan-limit |
| 15 | `sentinel` | sentinel, watch |
| 16 | `self-repair` | not built yet |
| 17 | `loop` | governor |
| 18 | `human-approval` | not built yet <!-- b140: mettre à jour à la fusion 18-19-20 --> |
| 19 | `vault` | not built yet <!-- b140: mettre à jour à la fusion 18-19-20 --> |
| 20 | `restore` | not built yet <!-- b140: mettre à jour à la fusion 18-19-20 --> |

`bash install.sh --list` prints this table from `layers.json`; if the two ever
differ, `layers.json` is right.

Some units need a tool you install yourself. `judge` needs the `codex` CLI.
`skill-guard` needs SkillSpector. `warden` only prints its firewall rules unless
you load them as root with nftables. Without its tool, a unit refuses; it never
passes by default.

## What it does

For each unit of the layer, install.sh builds the unit with `tools/publier-couche`
in a throwaway directory, then runs that build's own `install.sh`. The unit's
installer does the real work:

1. copies the unit to a staging directory and runs its tests there (nothing wired yet);
2. moves it to `~/.claude/integrity/<unit>/`;
3. backs up `~/.claude/settings.json` (timestamped), then merges the unit's hooks into it;
   every write is atomic (temporary file in the same directory, fsync, rename), and a
   `settings.json` that is a symlink is written through: the link stays a link.

install.sh takes one exclusive lock on `$HOME` before it reads what is installed and
holds it to the end of the run (one layer or `--all`); the units' installers reuse that
lock instead of waiting on it. Two installs never interleave.

If one unit of a layer fails (or the run stops on an error), the units this run added
are uninstalled again, in reverse order: `settings.json` is never left with half a
layer. If that rollback itself fails, install.sh says so and names the units still
installed. With `--all`, a failed layer is rolled back the same way, the other layers
stay installed, and the exit code is 1.

## Uninstall

`--desinstaller` removes, unit by unit in reverse order, the hooks and files the
units added (only those, the rest of the file is kept). When the last layer goes and
the JSON left equals the one from before the first layer, `settings.json` gets its
original bytes back, whatever order the layers were removed in. The
backups the installer wrote are deleted after the last layer goes, only when
`settings.json` matches the state before the first layer.

## Known limits

- A `settings.json` in CRLF comes back in LF after a full uninstall.
- An install made before this version, uninstalled out of order, may not get its original bytes back (the JSON stays correct).
- If a write fails during the final restore, running the uninstall again does not retry the restore (the hooks are already removed).
- A `settings.json` that is a symlink to a missing target: the uninstall removes the link and leaves the target it created.

## Check it

```
python3 -m pytest tests/test_layers.py -q
```

The tests point `HOME` to a temporary directory; they never touch your `~/.claude`.

The manual way, without any script, stays: [install-claude-code.md](install-claude-code.md).
