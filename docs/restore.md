# Restore

Layer 20. `adapters/claude-code/restore/restore.py` backs up the folders you name to a borg repository **you
choose**, every night, and proves the copies come back.

## Use

    python3 adapters/claude-code/restore/restore.py install --repo /mnt/disk/borg --paths '~/work,~/notes' --init
    python3 adapters/claude-code/restore/restore.py backup
    python3 adapters/claude-code/restore/restore.py verify

`install` takes the repository from `--repo`, else from `$RESTORE_BORG_REPO`, else asks you at the terminal; with
none of the three it refuses and writes nothing. It writes a small config and two systemd user units
(`restore-backup.service`, `restore-backup.timer`, 02:00 nightly) into `~/.config/systemd/user`. It never enables
or starts them: it prints `systemctl --user enable --now restore-backup.timer` for you to run. `--init` creates
the repository (`--encryption repokey` by default: set `$BORG_PASSPHRASE`; `--encryption none` for none).

`verify` restores the latest archive into a throwaway directory, compares every file with the source by
sha256, removes the directory, and exits 0 (identical), 1 (differences listed) or 2 (could not run).

Quote `--paths` as shown: the tool expands `~` itself, while an unquoted `~/work,~/notes` is expanded by the
shell for the first `~` only. A local `--repo` may be relative: it is stored as an absolute path.

## Known limits

- Needs `borg` on PATH. Without it the layer's tests fail on purpose (a restore layer whose round trip was never run is not a pass), so the layer is not installed.
- `verify` compares the archive with the source as it is NOW. A file edited since the last backup shows as a
  difference: run it right after a backup, or read the list as "changed since".
- The passphrase is never written by the tool. For the timer, give the unit your own `EnvironmentFile=` with
  `BORG_PASSPHRASE`; without it an encrypted repository fails at 02:00.
- One repository, one list of folders. No pruning (`borg prune`), no off-site copy, no alert when a night fails:
  watch `systemctl --user status restore-backup.service`.
- Symlinks and special files are ignored by the comparison (regular files only); ownership and mode are not compared.
- Restoring a lost machine from the repository is a manual `borg extract`; the tool proves the copies are
  readable, it does not rebuild a host.
