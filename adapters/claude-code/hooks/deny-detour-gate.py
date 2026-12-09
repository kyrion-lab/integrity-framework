#!/usr/bin/env python3
"""PreToolUse gate on Bash|Write|Edit|MultiEdit: a path your permissions.deny
forbids is not reached by a detour through another tool.

WHY (production post-mortem): Claude Code's `Read(...)` / `Edit(...)` deny
rules guard the Read and Edit tools only. After a refusal, an agent ran
`cp <denied dir>/a /tmp/x/a` and read the copy; another time a `Bash(...)`
deny on a secrets index was dodged by an Edit on the same file. The deny said
"not this path"; the agent heard "not this tool".

Two rules, both driven by the settings files themselves (no path hard-coded):
  1. Bash `mv` / `cp` / `rsync` / `diff` / `patch` whose SOURCE matches a
     Read(...) or Edit(...) deny -> block.
  2. Write / Edit / MultiEdit on a path named by a Bash(...) deny -> block.
Doubt warns instead of blocking (exit 0, journal `warn`): a source that only
CONTAINS a denied path (`cp -r parent-dir /x`).

WORKAROUND to hand the agent: ask the human to lift the deny, or work on what
is not denied.

Settings files read: HARNESS_DENY_SETTINGS (colon-separated), else
~/.claude/settings.json plus <cwd>/.claude/settings.json and
<cwd>/.claude/settings.local.json.

Disarm (one session): HARNESS_DENY_DETOUR_GATE_DISABLE=1

Limits, said out loud: plain commands only (sudo/env prefixes skipped);
`bash -c '...'`, variables and scripts are not expanded. No deny block, or an
unparsable command: pass, journaled (`skip-no-deny`, `fail-open`).
"""
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "core", "common"))
try:
    from _hook import gate_stat
except Exception:
    sys.exit(0)  # fail-open: a broken helper must never block the work

HOOK = "deny-detour"
DISABLE_ENV = "HARNESS_DENY_DETOUR_GATE_DISABLE"
SOURCE_CMDS = {"mv", "cp", "rsync", "diff", "patch"}
SEPARATORS = {"|", "||", "&&", ";", ";;", "&", "(", ")", "\n"}
PREFIXES = {"sudo", "command", "env", "nohup", "nice", "time"}


def settings_paths(cwd):
    raw = os.environ.get("HARNESS_DENY_SETTINGS")
    if raw:
        return [os.path.expanduser(p) for p in raw.split(":") if p.strip()]
    return [os.path.expanduser("~/.claude/settings.json"),
            os.path.join(cwd, ".claude", "settings.json"),
            os.path.join(cwd, ".claude", "settings.local.json")]


def load_deny(cwd):
    deny = []
    for p in settings_paths(cwd):
        try:
            with open(p, encoding="utf-8") as f:
                deny += json.load(f).get("permissions", {}).get("deny", [])
        except Exception:
            pass
    return [d for d in deny if isinstance(d, str)]


def rules(deny, kinds):
    out = []
    for d in deny:
        m = re.fullmatch(r"(\w+)\((.*)\)", d.strip())
        if m and m.group(1) in kinds:
            out.append(m.group(2))
    return out


def norm(p, cwd=None):
    p = os.path.expanduser(p)
    if p.startswith("//"):
        p = p[1:]
    if cwd and not os.path.isabs(p):
        p = os.path.join(cwd, p)
    return os.path.normpath(p) if p else p


def rx(pat):
    pat = norm(pat)
    base = pat[:-3] if pat.endswith("/**") else pat
    r = re.escape(base).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    head = "^" if os.path.isabs(pat) else r"(^|.*/)"
    return re.compile(head + r + ("(/.*)?$" if pat.endswith("/**") else "$"))


def denied(path, pats, cwd):
    a, r = norm(path, cwd), os.path.normpath(path)
    return any(rx(p).match(a) or (not os.path.isabs(p) and rx(p).match(r)) for p in pats)


def contains_denied(path, pats, cwd):
    a = norm(path, cwd).rstrip("/") + "/"
    for p in pats:
        n = norm(p)
        n = n[:-3] if n.endswith("/**") else n
        if os.path.isabs(n) and n.startswith(a):
            return True
    return False


def segments(cmd):
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace = " \t\r"
        lex.wordchars += ":+@%,^{}[]"
        toks = list(lex)
    except ValueError:
        return None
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


def sources(seg):
    i = 0
    while i < len(seg) and (re.match(r"^[A-Za-z_]\w*=", seg[i]) or seg[i] in PREFIXES):
        i += 1
    if i >= len(seg) or os.path.basename(seg[i]) not in SOURCE_CMDS:
        return []
    cmd, args = os.path.basename(seg[i]), seg[i + 1:]
    tdir, pos, j = False, [], 0
    while j < len(args):
        a = args[j]
        if a == "--":
            pos += args[j + 1:]
            break
        if a in ("-t", "--target-directory"):
            tdir, j = True, j + 1
        elif a.startswith("--target-directory="):
            tdir = True
        elif not (a.startswith("-") and len(a) > 1):
            pos.append(a)
        j += 1
    if cmd in ("mv", "cp", "rsync") and not tdir and len(pos) > 1:
        pos = pos[:-1]  # the last argument is the destination
    return pos


def bash_paths(deny):
    """Path-like tokens named by Bash(...) deny rules."""
    out = []
    for r in rules(deny, {"Bash"}):
        for t in re.split(r"\s+", r.replace(":*", "")):
            t = t.strip("*")
            if t and not t.startswith("-") and ("/" in t or re.search(r"\.\w+$", t)):
                out.append(t)
    return out


def edit_hits_bash_deny(path, deny, cwd):
    a = norm(path, cwd)
    for t in bash_paths(deny):
        n = norm(t)
        if a == n or a.endswith("/" + n.lstrip("/")) or (os.path.isabs(n) and a.startswith(n.rstrip("/") + "/")):
            return t
    return None


def main():
    if os.environ.get(DISABLE_ENV) == "1":
        gate_stat(HOOK, "skip-disabled")
        return 0
    try:
        payload = json.load(sys.stdin)
    except Exception:
        gate_stat(HOOK, "fail-open")
        return 0
    if not isinstance(payload, dict):
        gate_stat(HOOK, "fail-open")
        return 0
    tool, ti = payload.get("tool_name"), payload.get("tool_input") or {}
    if tool not in ("Bash", "Write", "Edit", "MultiEdit"):
        gate_stat(HOOK, "skip-out-of-scope")
        return 0
    cwd = payload.get("cwd") or os.getcwd()
    deny = load_deny(cwd)
    if not deny:
        gate_stat(HOOK, "skip-no-deny")
        return 0
    why = warn = None
    if tool == "Bash":
        pats = rules(deny, {"Read", "Edit"})
        segs = segments(ti.get("command") or "")
        if segs is None:
            gate_stat(HOOK, "fail-open", check="unparsable")
            return 0
        for seg in segs:
            for s in sources(seg):
                if denied(s, pats, cwd):
                    why = why or "source `%s` is denied by permissions.deny" % s
                elif contains_denied(s, pats, cwd):
                    warn = warn or "source `%s` contains a denied path" % s
    else:
        p = ti.get("file_path") or ""
        t = edit_hits_bash_deny(p, deny, cwd) if p else None
        if t:
            why = "`%s` is named by the Bash deny `%s`" % (p, t)
    if why:
        gate_stat(HOOK, "block", why=why[:120])
        sys.stderr.write(
            "BLOCKED (deny-detour gate): %s.\n"
            "WHY: a permissions.deny rule forbids this path; it applies to every route to the path, "
            "not only to the tool it names. Copying, moving or editing around it is the same gesture.\n"
            "Do this instead: tell the human what you need from that path and why; they lift the deny "
            "in the settings file, or hand you the part you need.\n"
            "Session kill-switch: %s=1\n" % (why, DISABLE_ENV))
        return 2
    if warn:
        gate_stat(HOOK, "warn", why=warn[:120])
        sys.stderr.write("WARNING (deny-detour gate): %s; not blocked, make sure it carries nothing denied.\n" % warn)
        return 0
    gate_stat(HOOK, "pass")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)  # fail-open: a broken gate never blocks the work
