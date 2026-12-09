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
(`tests/test_layers.py` checks it). Some layers have no Claude Code unit yet
(intent-lock, airlock-warden, library-shield, token-budget, self-repair), and three
are human gestures with nothing to install (human-approval, vault, restore). For
those, install.sh prints `not built yet, skipped` and goes on: it does not fail.
`--all` ends on one line that says it: `12 installed, 8 not built yet: <slugs>`.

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
