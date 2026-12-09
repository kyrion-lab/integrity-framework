#!/usr/bin/env python3
"""_state.py -- shared paths, ledger and journal reader for the governor.

The governor produces FILES and LEDGER LINES, nothing else. It never arms a
gate, never edits a hook, never touches a settings file. Everything it writes
lives under `$HARNESS_STATE_DIR/governor/`:

    proposals routed to        to-build/            (viable, technical class)
                               awaiting-operator/   (viable, life class + trial reviews)
                               pending-judge/       (a judge did not speak)
                               archive/             (killed by a judge, auditable)
    raw verdicts               verdicts/<slug>-<ts>.json
    observation trials         trials/<stem>.json
    audit page                 audit-decisions.md   (deleted when nothing is due)
    aliveness of the audit     audit-log.jsonl
    one line per decision      ledger.jsonl

State paths come from `_hook` (HARNESS_STATE_DIR / HARNESS_GATE_STATS): they
are never recomputed here, so a test that isolates the state directory
isolates the governor with it.

Environment:
- HARNESS_GOVERNOR_LEDGER   ledger path override (default: <governor>/ledger.jsonl)
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime, timedelta

try:
    import fcntl
except ImportError:          # non-POSIX: no lock, same behaviour as before
    fcntl = None

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir, "common"))

from _hook import GATE_STATS, STATE_DIR, gate_stat, mask_secrets  # noqa: E402,F401

GOVERNOR_DIR = os.path.join(STATE_DIR, "governor")
LEDGER = os.path.expanduser(
    os.environ.get("HARNESS_GOVERNOR_LEDGER") or os.path.join(GOVERNOR_DIR,
                                                              "ledger.jsonl"))

# Routing folders. The status vocabulary is closed: a status that is not in
# this table has no folder, which makes a silent new status impossible.
FOLDERS = {
    "viable-to-build": "to-build",
    "awaiting-operator": "awaiting-operator",
    "judge-unavailable": "pending-judge",
    "rejected-by-judges": "archive",
}


def gov_path(*parts: str) -> str:
    return os.path.join(GOVERNOR_DIR, *parts)


def ensure_dir(*parts: str) -> str:
    path = gov_path(*parts)
    os.makedirs(path, exist_ok=True)
    return path


def int_env(name: str, default: int) -> int:
    """Positive integer from the environment; anything else is ignored, so a
    typo cannot silently widen a window or disarm a threshold."""
    raw = (os.environ.get(name) or "").strip()
    # str.isdigit() accepts characters int() rejects (superscripts): ASCII only
    return int(raw) if raw.isascii() and raw.isdigit() and int(raw) > 0 else default


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def cutoff_iso(days: int) -> str:
    return (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")


def read_journal(since: str = "", until: str = "", results=None, strict: bool = False):
    """Records of the gate-stats journal, filtered. Fail-open: an unreadable or
    absent journal yields [] and the caller reports zero, never an error.
    With `strict=True` a journal that EXISTS but cannot be read raises OSError,
    so a caller that would turn "zero" into a verdict can say "not measured".

    Timestamps are compared as strings: `datetime.isoformat(timespec="seconds")`
    is fixed-width, so lexical order IS chronological order.
    """
    out = []
    try:
        with open(GATE_STATS, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue          # a corrupt line is skipped, not fatal
                if not isinstance(rec, dict):
                    continue
                ts = str(rec.get("ts") or "")
                if since and ts < since:
                    continue
                if until and ts > until:
                    continue
                if results and rec.get("result") not in results:
                    continue
                out.append(rec)
    except FileNotFoundError:
        return []
    except OSError:
        if strict:
            raise
        return []
    return out


def ledger_append(title: str, status: str, reference: str,
                  kind: str = "gate-proposal") -> str:
    """One line per governance decision, appended. Returns the assigned id, or "" when the line could not be written.

    The id is `<day>-NN`, NN being the next free number of the day, so two runs
    on the same day never collide. Every field a human decision will need later
    exists from the start and stays empty until it is filled: an entry that has
    to be re-shaped later is an entry nobody updates.
    """
    day = date.today().isoformat()
    path = os.path.abspath(LEDGER)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # One lock around read-max + append: two concurrent runs cannot draw
        # the same id. A failed write returns "" so no caller announces an
        # entry that does not exist.
        with open(path, "a+", encoding="utf-8") as fh:
            if fcntl:
                fcntl.flock(fh, fcntl.LOCK_EX)
            fh.seek(0)
            seen = 0
            for line in fh:
                found = re.search(r'"id"\s*:\s*"%s-(\d+)"' % day, line)
                if found:
                    seen = max(seen, int(found.group(1)))
            rec = {"id": "%s-%02d" % (day, seen + 1), "type": kind, "title": title,
                   "reference": reference, "date": day, "status": status,
                   "decided_by": "", "decided_on": "", "route": "governor",
                   "verified_on": "", "verified_proof": ""}
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
    except OSError:
        return ""
    return rec["id"]
