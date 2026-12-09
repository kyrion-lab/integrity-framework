#!/usr/bin/env python3
"""PreToolUse gate on Bash|Write|Edit|MultiEdit: a STANDING settings file is
never edited without an explicit human GO, whatever the tool.

WHY (production post-mortem): an agent wired a hook into the shared settings
file on its own initiative. The vendor's built-in auto-mode classifier did
stop it that day, but that classifier is not ours: it does not bite in
accept-edits mode, and it can be recalibrated at any time without notice.
Mutating a global settings file is not a local edit -- it changes the
STANDING behavior of every pane on that machine at its next boot. That call
belongs to the human operator.

A second post-mortem, folded in: an agent refused by its permission prompt
added the allow rule to its own settings file, then did the refused gesture.
The one being watched must not be able to undo its own guard, and an Edit
gate alone is dodged by `sed -i`, a redirection or a `cp` onto the file.
So Bash is read too: redirection (`>`, `>>`), `tee`, `truncate`, the
destination of `cp` / `mv` / `install` / `ln` / `rsync`, in-place `sed -i` /
`perl -i`, and a `*.json` path named next to an inline python/node/perl/ruby
that writes. Reads (`cat`, `jq`, `grep`) pass. Limit: `$HOME` and other
variables are not expanded; a script file is not read.

Rule: Write / Edit / MultiEdit / such a Bash write on a protected settings file -> BLOCK exit 2,
unless a fresh GO stamp (< 30 min) was posted AFTER a real human GO. Same
family of lock as the other stamped gates: short window, auditable trace.
The stamp is never forged without a real GO: the gesture is journaled
(gate-stats plus the stamp's own content), so a forged GO is visible after
the fact.

Environment:
- HARNESS_PROTECTED_SETTINGS  colon-separated protected config paths
                              (default: ~/.claude/settings.json). An entry
                              ending with "/" (or naming an existing
                              directory) protects the settings FAMILY inside
                              that directory.
- HARNESS_SETTINGS_STAMP      human-GO stamp path
                              (default: $HARNESS_STATE_DIR/settings-go.stamp)

Disarm (one session): HARNESS_SETTINGS_GO_GATE_DISABLE=1
"""
from __future__ import annotations

import ast
import os
import re
import shlex
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "core", "common"))
try:
    from _hook import STATE_DIR, gate_stat, read_stdin_json
except Exception:
    sys.exit(0)  # no helper, no gate: fail-open before anything else

HOOK = "settings-go"
TTL_S = 30 * 60
DEFAULT_PROTECTED = "~/.claude/settings.json"
# Inside a protected directory, the whole settings family is protected: the
# sibling files are read at boot exactly like the main one.
FAMILY_EXACT = ("settings.json", "settings.local.json")
FAMILY_SUFFIX = "-settings.json"


def protected_targets() -> tuple[set[str], set[str]]:
    """(exact files, directories) drawn from HARNESS_PROTECTED_SETTINGS.

    Each colon-separated entry is either a FILE (protected as itself, and its
    directory joins the settings-family scan) or a DIRECTORY -- an entry
    ending with "/" or naming an existing directory -- whose settings family
    is protected. Example:
    `HARNESS_PROTECTED_SETTINGS=~/.claude/settings.json:~/.config/agent/`
    """
    raw = os.environ.get("HARNESS_PROTECTED_SETTINGS") or DEFAULT_PROTECTED
    files: set[str] = set()
    dirs: set[str] = set()
    for item in raw.split(":"):
        item = item.strip()
        if not item:
            continue
        p = os.path.normpath(os.path.expanduser(item))
        if item.endswith("/") or os.path.isdir(p):
            dirs.add(p)
        else:
            files.add(p)
            dirs.add(os.path.dirname(p))
    return files, dirs


def is_protected(path: str, cwd: str = "") -> bool:
    """True only for a protected settings file: zero false positives elsewhere.

    A relative path is resolved against the session cwd, otherwise the same
    file reached by a shorter name would walk straight through the gate.
    """
    if not path:
        return False
    p = os.path.normpath(os.path.join(cwd or os.getcwd(),
                                      os.path.expanduser(path)))
    files, dirs = protected_targets()
    if p in files:
        return True
    if os.path.dirname(p) not in dirs:
        return False
    base = os.path.basename(p)
    return base in FAMILY_EXACT or base.endswith(FAMILY_SUFFIX)


# -- Bash: the same file reached through the shell --------------------------
# Folded in from a second gate on the reference machine: an agent that may not
# Edit its settings file wrote it with `sed -i`, a redirection or a copy.
SEPARATORS = {"|", "||", "&&", ";", ";;", "&", "(", ")", "\n"}
PREFIXES = {"sudo", "command", "env", "nohup", "nice", "time"}
DEST_LAST = {"cp", "mv", "install", "ln", "rsync"}
INTERP = {"python", "python3", "node", "perl", "ruby"}
REDIRECTS = (">", ">>", ">|", "&>")
OPERATORS = SEPARATORS | set(REDIRECTS)
QUOTED = "\x00"  # prefix of an operator-looking word that was quoted
WRITES = re.compile(r"open\([^)]*['\"][wax]\+?['\"]|write_text|write_bytes|json\.dump\(|\.write\(|"
                    r"writeFileSync|writeFile\(|os\.replace|os\.rename|shutil\.(?:copy|move)")


def segments(cmd: str):
    """Shell instructions with redirections kept as tokens. None if unparsable."""
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace = " \t\r"
        lex.wordchars += ":+@%,^{}[]$"
        toks = list(lex)
        # Same line read without quote removal: an operator that is still bare
        # there was unquoted; a quoted one is a plain word, not a redirection.
        raw = shlex.shlex(cmd, posix=False, punctuation_chars=True)
        raw.whitespace = " \t\r"
        raw.wordchars += ":+@%,^{}[]$"
        rawtoks = list(raw)
    except ValueError:
        return None
    if len(rawtoks) == len(toks):
        toks = [QUOTED + t if t in OPERATORS and r != t else t for t, r in zip(toks, rawtoks)]
    segs, cur = [], []
    for t in toks:
        if t in SEPARATORS:
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def _consts(node) -> list[str]:
    return [n.value for n in ast.walk(node)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and "\n" not in n.value]


def _write_call_paths(node: ast.Call) -> list[str]:
    """Constant paths of ONE call when that call writes a file, else []."""
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
    mod = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
    if name == "open" and not (isinstance(f, ast.Attribute) and mod not in ("io", "codecs")):
        mode = node.args[1] if len(node.args) > 1 else next(
            (k.value for k in node.keywords if k.arg == "mode"), None)
        if isinstance(mode, ast.Constant) and isinstance(mode.value, str) and re.search(r"[wax+]", mode.value):
            return _consts(node.args[0]) if node.args else []
        return []
    if name in ("write_text", "write_bytes"):
        return _consts(node)
    if mod == "shutil" and name in ("copy", "copy2", "copyfile", "move", "copytree") or \
            mod == "os" and name in ("replace", "rename"):
        dest = node.args[1] if len(node.args) > 1 else next(
            (k.value for k in node.keywords if k.arg in ("dst", "dest")), None)
        return _consts(dest) if dest is not None else []
    return []


def python_write_targets(args: list[str], prog: str) -> list[str]:
    """Paths an inline interpreter line writes. Python is read as a syntax tree,
    one call at a time; anything else, or code that does not parse, falls back
    to the prudent rule: a write hint anywhere plus every .json path named."""
    code = next((args[k + 1] for k, a in enumerate(args[:-1]) if a == "-c"), None)
    if prog.startswith("python") and code is not None:
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError):
            tree = None
        if tree is not None:
            return [c for n in ast.walk(tree) if isinstance(n, ast.Call) for c in _write_call_paths(n)]
    text = " ".join(args)
    return re.findall(r"[\w.~/-]+\.json", text) if WRITES.search(text) else []


def bash_write_targets(cmd: str) -> list[str]:
    """Paths the command WRITES: redirection, tee, copy/move destination,
    in-place sed/perl, truncate, and any path named next to an inline
    interpreter that writes. Reads (cat, jq, grep) name nothing here."""
    segs = segments(cmd)
    if segs is None:
        return []
    out: list[str] = []
    for seg in segs:
        for k, t in enumerate(seg[:-1]):
            if t in REDIRECTS:
                out.append(seg[k + 1])
        i = 0
        while i < len(seg) and (seg[i] in PREFIXES or re.match(r"^[A-Za-z_]\w*=", seg[i])):
            i += 1
        if i >= len(seg):
            continue
        prog = os.path.basename(seg[i])
        args = [a for a in seg[i + 1:] if a not in REDIRECTS]
        pos = [a for a in args if not a.startswith("-")]
        if prog in ("tee", "truncate"):
            out += pos
        elif prog in DEST_LAST and len(pos) >= 2:
            out.append(pos[-1])
        elif prog in ("sed", "perl") and any(re.match(r"^-[a-zA-Z]*i", a) or a.startswith("--in-place")
                                             for a in args):
            out += pos
        elif prog in INTERP:
            out += python_write_targets(seg[i + 1:], prog)
    return out


def stamp_path() -> str:
    """Path of the human-GO stamp, shared with the other stamped gates."""
    return os.environ.get("HARNESS_SETTINGS_STAMP") or os.path.join(
        STATE_DIR, "settings-go.stamp")


def stamp_is_fresh() -> bool:
    try:
        return (time.time() - os.path.getmtime(stamp_path())) < TTL_S
    except OSError:
        return False


def main() -> None:
    if os.environ.get("HARNESS_SETTINGS_GO_GATE_DISABLE") == "1":
        gate_stat(HOOK, "skip-disabled")
        sys.exit(0)
    data = read_stdin_json()
    if not data:
        gate_stat(HOOK, "fail-open")
        sys.exit(0)  # unreadable input: never block blindly
    tool = data.get("tool_name")
    if tool not in ("Write", "Edit", "MultiEdit", "Bash"):
        gate_stat(HOOK, "skip-out-of-scope")
        sys.exit(0)
    cwd = data.get("cwd") or os.getcwd()
    if tool == "Bash":
        command = (data.get("tool_input") or {}).get("command") or ""
        if segments(command) is None:
            gate_stat(HOOK, "fail-open")
            sys.exit(0)  # unparsable line: pass, journaled, never block blindly
        hits = [t for t in bash_write_targets(command)
                if is_protected(t, cwd)]
        path = hits[0] if hits else ""
    else:
        path = (data.get("tool_input") or {}).get("file_path") or ""
    if not is_protected(path, cwd):
        gate_stat(HOOK, "pass")
        sys.exit(0)
    if stamp_is_fresh():
        gate_stat(HOOK, "skip-stamp", path=path)
        sys.exit(0)
    gate_stat(HOOK, "block", path=path, tool=tool)
    sys.stderr.write(
        "BLOCKED (settings-go gate): editing a STANDING settings file without "
        "an explicit human GO.\n"
        f"  file: {path}\n"
        "A shared settings file changes the behavior of EVERY pane on this "
        "machine at its next boot: that call belongs to the human operator, "
        "not to the model. Do not lean on the vendor's auto-mode classifier "
        "either -- it does not bite in accept-edits mode and can be "
        "recalibrated at any time.\n"
        "1. TELL the operator what you want to wire and why;\n"
        "2. after an explicit GO, refresh the stamp:\n"
        "     touch \"${HARNESS_SETTINGS_STAMP:-$HOME/.harness/"
        "settings-go.stamp}\"\n"
        "3. redo the edit (30-minute window, journaled as skip-stamp). Writing the\n"
        "   file from the shell (sed -i, a redirection, cp onto it) is the same\n"
        "   edit and needs the same GO.\n"
        "NEVER forge the stamp without a real GO: every gesture lands in the "
        "gate-stats journal.\n"
        "Session kill-switch: HARNESS_SETTINGS_GO_GATE_DISABLE=1\n"
    )
    sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
