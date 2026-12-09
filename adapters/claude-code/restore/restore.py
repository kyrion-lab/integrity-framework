#!/usr/bin/env python3
"""Restore (layer 20): a nightly borg backup to a repository YOU choose, and a test that proves it restores.

    restore.py install --repo /mnt/disk/borg --paths '~/work,~/notes' [--init] [--units-dir DIR] [--config FILE]
    restore.py backup  [--config FILE]
    restore.py verify  [--config FILE]

install   asks for the borg repository when --repo and $RESTORE_BORG_REPO are both absent (a person at a
          terminal chooses where the copies go; nothing is assumed). It writes the config file and two systemd USER
          unit files (restore-backup.service / .timer, 02:00 nightly). It never enables or starts anything: the
          last line it prints is the command you run yourself. --init creates the repository (needs
          $BORG_PASSPHRASE, or --encryption none).
backup    one `borg create` of the configured paths, archive named restore-<UTC stamp>.
verify    restores the latest archive into a throwaway directory and compares every restored file with the
          source (sha256). rc 0 = identical, rc 1 = differences listed, rc 2 = could not run.

The passphrase is never written to a file by this tool: borg reads $BORG_PASSPHRASE (put it in the unit's
EnvironmentFile yourself). Standard library only; needs `borg` on PATH.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

DEFAULT_CONFIG = os.path.join(os.path.expanduser("~"), ".config", "integrity-restore", "restore.json")
DEFAULT_UNITS = os.path.join(os.path.expanduser("~"), ".config", "systemd", "user")

SERVICE = """[Unit]
Description=Integrity Framework restore layer: nightly borg backup

[Service]
Type=oneshot
ExecStart={python} {script} backup --config {config}
Nice=10
"""
TIMER = """[Unit]
Description=Integrity Framework restore layer: nightly borg backup at 02:00

[Timer]
OnCalendar=*-*-* 02:00:00
Persistent=true
RandomizedDelaySec=10min
Unit=restore-backup.service

[Install]
WantedBy=timers.target
"""


def sd_quote(s):
    """One systemd command-line word: double-quoted, with backslash, quote, % and $ escaped."""
    return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")


def norm_repo(repo):
    """A local repository path becomes absolute (borg runs from other directories); ssh://, user@host:path and
    host:path are left alone."""
    if "://" in repo or re.match(r"^[^/]*:", repo):
        return repo
    return os.path.abspath(os.path.expanduser(repo))


def die(msg, rc=2):
    sys.stderr.write("restore: %s\n" % msg)
    sys.exit(rc)


def borg(*args, cwd=None):
    if not shutil.which("borg"):
        die("borg is not on PATH")
    return subprocess.run(["borg", *args], cwd=cwd, capture_output=True, text=True)


def load(config):
    try:
        with open(config, encoding="utf-8") as f:
            cfg = json.load(f)
        assert cfg["repo"] and cfg["paths"]
        cfg["repo"] = norm_repo(cfg["repo"])
        return cfg
    except (OSError, ValueError, KeyError, AssertionError):
        die("no usable config at %s (run `install` first)" % config)


def cmd_install(a):
    repo = a.repo or os.environ.get("RESTORE_BORG_REPO", "")
    if not repo:
        if not sys.stdin.isatty():
            die("no repository: pass --repo, set RESTORE_BORG_REPO, or run from a terminal to be asked")
        repo = input("Where should the borg copies go (repository path or ssh://...)? ").strip()
    if not repo:
        die("no repository chosen, nothing written")
    paths = [os.path.abspath(os.path.expanduser(p)) for p in a.paths.split(",") if p.strip()]
    if not paths:
        die("--paths is empty")
    if a.init:
        r = borg("init", "--encryption=" + a.encryption, repo)
        if r.returncode != 0:
            die("borg init failed: %s" % r.stderr.strip()[-300:])
    a.config = os.path.abspath(a.config)
    os.makedirs(os.path.dirname(a.config), exist_ok=True)
    with open(a.config, "w", encoding="utf-8") as f:
        json.dump({"repo": norm_repo(repo), "paths": paths}, f, indent=2)
    os.makedirs(a.units_dir, exist_ok=True)
    unit = {"python": sd_quote(sys.executable), "script": sd_quote(os.path.abspath(__file__)),
            "config": sd_quote(a.config)}
    with open(os.path.join(a.units_dir, "restore-backup.service"), "w", encoding="utf-8") as f:
        f.write(SERVICE.format(**unit))
    with open(os.path.join(a.units_dir, "restore-backup.timer"), "w", encoding="utf-8") as f:
        f.write(TIMER)
    print("config: %s\nunits written (not enabled): %s" % (a.config, a.units_dir))
    print("to enable the nightly run: systemctl --user enable --now restore-backup.timer")


def cmd_backup(a):
    cfg = load(a.config)
    name = "restore-" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    r = borg("create", "%s::%s" % (cfg["repo"], name), *cfg["paths"])
    sys.stderr.write(r.stderr)
    if r.returncode != 0:
        die("borg create failed (rc %d)" % r.returncode, 1)
    print("archive: " + name)


def tree(root):
    """{relative path: sha256} of every regular file under root."""
    out = {}
    for base, _dirs, files in os.walk(root):
        for n in files:
            p = os.path.join(base, n)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            out[os.path.relpath(p, root)] = h.hexdigest()
    return out


def cmd_verify(a):
    cfg = load(a.config)
    r = borg("list", "--short", "--last", "1", cfg["repo"])
    names = r.stdout.split()
    if r.returncode != 0 or not names:
        die("no archive to restore in %s: %s" % (cfg["repo"], r.stderr.strip()[-200:]))
    archive = names[-1]
    scratch = tempfile.mkdtemp(prefix="restore-verify-")
    try:
        x = borg("extract", "%s::%s" % (cfg["repo"], archive), cwd=scratch)
        if x.returncode != 0:
            die("borg extract failed: %s" % x.stderr.strip()[-300:])
        bad = []
        for src in cfg["paths"]:
            got = os.path.join(scratch, src.lstrip("/"))
            if not os.path.isdir(src):
                die("source folder is missing, nothing to compare: %s" % src)
            want, have = tree(src), (tree(got) if os.path.isdir(got) else {})
            if not want and not have:
                die("no regular file under %s in the source or in the archive, nothing compared" % src)
            for rel in sorted(set(want) | set(have)):
                if want.get(rel) != have.get(rel):
                    bad.append(os.path.join(src, rel))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if bad:
        print("DIFFERENT (%d): archive %s\n%s" % (len(bad), archive, "\n".join(bad[:20])))
        sys.exit(1)
    print("IDENTICAL: archive %s restored into a throwaway directory and matches the source" % archive)


def main(argv):
    p = argparse.ArgumentParser(description="borg backup + restore test")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install")
    i.add_argument("--repo")
    i.add_argument("--paths", required=True)
    i.add_argument("--init", action="store_true")
    i.add_argument("--encryption", default="repokey")
    i.add_argument("--units-dir", default=DEFAULT_UNITS)
    for name in ("install", "backup", "verify"):
        (i if name == "install" else sub.add_parser(name)).add_argument("--config", default=DEFAULT_CONFIG)
    a = p.parse_args(argv)
    {"install": cmd_install, "backup": cmd_backup, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main(sys.argv[1:])
