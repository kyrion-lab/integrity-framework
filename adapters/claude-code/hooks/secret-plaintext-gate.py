#!/usr/bin/env python3
"""PreToolUse gate on Bash, Read, Write, Edit, MultiEdit: an agent neither reads nor writes a secret in clear.

WHY (production post-mortem): to debug a failing call, an agent ran `cat .env`, then `echo $API_KEY`. The key
landed in the tool output, hence in the transcript and the logs, and had to be rotated. Secrets belong in the
vault (age, see docs/vault.md), handed to a single process at launch by `harness-vault run`.

What it refuses (exit 2):
- Bash: a reader (cat, head, tail, grep, sed, awk, less, bat, strings, xxd, base64 ...) on a secret file:
  `.env` and `.env.*`, `.netrc`, `~/.aws/credentials`, an SSH private key, the vault identity; `echo` / `printf` of
  a secret-named variable ($API_KEY, ${GITHUB_TOKEN}, $DB_PASSWORD ...); a dump of the environment (`env`,
  `printenv`, `export -p`, `declare -x`); a write of a literal key into a secret file by redirect or `tee`.
- Read: the same secret files.
- Write / Edit / MultiEdit: text that holds a literal key (sk-..., AKIA..., ghp_..., xox?-..., an AGE-SECRET-KEY, a
  PEM private key block), or a secret-named assignment with a literal value in a `.env` file, a shell profile, a
  settings file.

What it lets through: `.env.example`, `.env.sample`, `.env.template`; a read reduced to names or counts
(`cut -d= -f1`, `sed 's/=.*//'`, `grep -c|-q|-l`, `wc`); `${KEY:+set}` and `[ -n "$KEY" ]` tests; `ls`, `stat`,
`test` on a secret file; `harness-vault run`; a value taken by reference (`$VAR`, `${VAR}`, `<placeholder>`).

WORKAROUND to hand the agent: names only (`cut -d= -f1 .env`), a presence test (`[ -n "${KEY:-}" ]`), and
`harness-vault run NAME -- <command>` so the value never reaches the output.

Escape tag, in a Bash command: [SECRET-AUTHORIZED reason=<text with no closing bracket>]. A hook cannot tell who wrote
the command: the tag is a visible, logged convention (gate-stats), not a proof of human origin. Only the
kill switch below, set in the environment before the session starts, is out of the agent's reach.
Disarm (one session): HARNESS_SECRET_PLAINTEXT_GATE_DISABLE=1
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

HOOK = "secret-plaintext"
DISABLE_ENV = "HARNESS_SECRET_PLAINTEXT_GATE_DISABLE"
AUTH_RE = re.compile(r"\[SECRET-AUTHORIZED\s+reason=[^\]]+\]")
SEPARATORS = {"|", "||", "&&", ";", ";;", "&", "(", ")", "\n"}
PREFIXES = {"sudo", "command", "nice", "nohup", "time", "exec"}
READERS = {"cat", "less", "more", "head", "tail", "sed", "awk", "gawk", "grep", "egrep", "fgrep", "rg", "ag",
           "bat", "nl", "tac", "xxd", "od", "hexdump", "strings", "base64", "cut", "sort", "uniq", "jq", "view",
           "vim", "vi", "nano", "emacs"}
NAME_PART = r"[A-Za-z0-9_]*(?:API_?KEY|TOKEN|SECRET|PASSWORD|PASSWD|PRIVATE_KEY|ACCESS_KEY|CREDENTIALS?)[A-Za-z0-9_]*"
SECRET_VAR = re.compile(r"\$(?:\{(" + NAME_PART + r")[^}]*\}|(" + NAME_PART + r")\b)", re.I)
SAFE_EXPANSION = re.compile(r"\$\{#[A-Za-z0-9_]+\}|\$\{[A-Za-z0-9_]+:?\+[^}]*\}")  # length, ${K:+word}
KEY_SHAPE = re.compile(
    r"sk-ant-[A-Za-z0-9_\-]{20,}|sk-[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
    r"|xox[abprs]-[A-Za-z0-9\-]{10,}|AGE-SECRET-KEY-1[A-Z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----")
ASSIGN = re.compile(r"(?<![A-Za-z0-9_])" + NAME_PART + r"[\"']?\s*[=:]\s*[\"']?"
                    r"(?!\$|\{|<|\(|your|xxx|change|example|placeholder|todo)([A-Za-z0-9_\-/+.=]{12,})", re.I)
REDUCER = re.compile(r"^cut\b.*-d\s*['\"]?=['\"]?\s*-f\s*1\b|^sed\b.*s/=\.\*//|^awk\b.*-F\s*=.*\$1"
                     r"|^wc\b|^grep\s+-[a-zA-Z]*[cqlL]\b")
EXAMPLE_SUFFIX = (".example", ".sample", ".template", ".dist", ".defaults")
PROFILES = {".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile", ".zshenv", ".envrc", "environment"}
SSH_KEYS = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}


def vault_identities():
    """The identity files harness-vault will use: HARNESS_VAULT_IDENTITY, else <HARNESS_VAULT_DIR>/identity.txt."""
    out = set()
    ident = os.environ.get("HARNESS_VAULT_IDENTITY")
    if ident:
        out.add(os.path.abspath(os.path.expanduser(ident)))
    vdir = os.environ.get("HARNESS_VAULT_DIR")
    if vdir:
        out.add(os.path.abspath(os.path.join(os.path.expanduser(vdir), "identity.txt")))
    return out


def is_secret_path(path):
    p = os.path.expanduser(path or "")
    base = os.path.basename(p)
    if not base or base.endswith(EXAMPLE_SUFFIX):
        return False
    if base == ".env" or base.startswith(".env."):
        return True
    if base in (".netrc", "_netrc") or base in SSH_KEYS:
        return True
    if base == "credentials" and os.path.basename(os.path.dirname(p)) == ".aws":
        return True
    if base.endswith("identity.txt") and "harness-vault" in p:
        return True
    return os.path.abspath(p) in vault_identities()


def tokens(cmd):
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace = " \t\r"
        lex.wordchars += ":+@%,^{}[]$"
        return list(lex)
    except ValueError:
        return None


def segments(toks):
    """Segments with their pipeline number: only `|` keeps two segments in the same pipeline."""
    segs, cur, pipe = [], [], 0
    for t in toks:
        if t in SEPARATORS:
            if cur:
                segs.append((cur, pipe))
            cur = []
            if t != "|":
                pipe += 1
        else:
            cur.append(t)
    if cur:
        segs.append((cur, pipe))
    return segs


def command_of(seg):
    i = 0
    while i < len(seg) and (seg[i] in PREFIXES or re.match(r"^[A-Za-z_]\w*=", seg[i])):
        i += 1
    return seg[i:]


def is_reduced(segs, k):
    """True when this segment, or a later one of the SAME pipeline, cuts the output down to names or counts."""
    for seg, pipe in segs[k:]:
        if pipe != segs[k][1]:
            break
        if REDUCER.search(" ".join(command_of(seg))):
            return True
    return False


def secret_var_use(arg):
    for m in SECRET_VAR.finditer(arg):
        return m.group(1) or m.group(2)
    return None


def bash_reason(cmd):
    toks = tokens(cmd)
    if toks is None:
        return "fail-open", None
    segs = segments(toks)
    for k, (seg, _pipe) in enumerate(segs):
        reduced = is_reduced(segs, k)
        i = 0
        while i < len(seg) and (seg[i] in PREFIXES or re.match(r"^[A-Za-z_]\w*=", seg[i])):
            i += 1
        if i >= len(seg):
            continue
        name, args = os.path.basename(seg[i]), seg[i + 1:]
        if name in READERS and not reduced:
            flags = [a for a in args if re.fullmatch(r"-[a-zA-Z]+", a) or a.startswith("--")]
            counting = name in ("grep", "egrep", "fgrep", "rg") and any(
                re.fullmatch(r"-[a-zA-Z]*[cqlL]", f) or f in ("--count", "--quiet", "--files-with-matches") for f in flags)
            hit = [a for a in args if not a.startswith("-") and is_secret_path(a)]
            if not hit:
                hit = [args[j + 1] for j, a in enumerate(args[:-1]) if a == "<" and is_secret_path(args[j + 1])]
            if hit and not counting:
                return "block", "%s of %s" % (name, os.path.basename(hit[0]))
        if name in ("echo", "printf", "print"):
            for a in args:
                var = secret_var_use(SAFE_EXPANSION.sub("", a))  # ${KEY:+set}, ${#KEY} are not the value
                if var:
                    return "block", "%s of $%s" % (name, var)
        dump = (name in ("env", "printenv") and not [a for a in args if not a.startswith("-")]) \
            or (name == "export" and args == ["-p"]) or (name == "declare" and args[:1] in (["-x"], ["-p"], ["-xp"]))
        if dump and not reduced:
            return "block", "dump of the environment (%s)" % name
        if name == "printenv" and any(re.fullmatch(NAME_PART, a, re.I) for a in args) and not reduced:
            return "block", "printenv of a secret variable"
        if name == "tee":
            tgt = [a for a in args if not a.startswith("-") and is_secret_path(a)]
            if tgt and (KEY_SHAPE.search(cmd) or ASSIGN.search(cmd)):
                return "block", "literal secret written to " + os.path.basename(tgt[0])
        for j, a in enumerate(seg[:-1]):
            if a in (">", ">>") and is_secret_path(seg[j + 1]) and (KEY_SHAPE.search(cmd) or ASSIGN.search(cmd)):
                return "block", "literal secret written to " + os.path.basename(seg[j + 1])
    return None, None


def write_reason(path, text):
    if not text:
        return None
    base = os.path.basename(path or "")
    if base.endswith(EXAMPLE_SUFFIX):
        return None
    if KEY_SHAPE.search(text):
        return "literal key in " + (base or "the text")
    if (is_secret_path(path) or base in PROFILES or (base.endswith(".json") and "settings" in base)) \
            and ASSIGN.search(text):
        return "secret-named assignment with a literal value in " + base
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
    tool, inp = payload.get("tool_name"), payload.get("tool_input") or {}
    cmd, why = "", None
    if tool == "Bash":
        cmd = inp.get("command") or ""
        verdict, why = bash_reason(cmd)
        if verdict == "fail-open":
            gate_stat(HOOK, "fail-open")
            return 0
    elif tool == "Read":
        if is_secret_path(inp.get("file_path")):
            why = "Read of " + os.path.basename(inp["file_path"])
    elif tool in ("Write", "Edit", "MultiEdit"):
        texts = [inp.get("content"), inp.get("new_string")] + [e.get("new_string") for e in (inp.get("edits") or [])
                                                                if isinstance(e, dict)]
        why = write_reason(inp.get("file_path"), "\n".join(t for t in texts if isinstance(t, str)))
    else:
        gate_stat(HOOK, "skip-other-tool")
        return 0
    if not why:
        gate_stat(HOOK, "pass")
        return 0
    if tool == "Bash" and AUTH_RE.search(cmd):
        gate_stat(HOOK, "skip-authorized", pattern=why)
        return 0
    gate_stat(HOOK, "block", pattern=why)
    sys.stderr.write(
        "BLOCKED (secret-plaintext gate): %s would put a secret in clear in the transcript or on disk.\n"
        "WHY: whatever a tool prints or writes lands in the session log and stays there; a leaked key means a "
        "rotation. The vault exists so the value never passes through the agent.\n"
        "Do this instead: names only (`cut -d= -f1 .env`), a presence test (`[ -n \"${KEY:-}\" ]`), and "
        "`harness-vault run NAME -- <command>` to hand the value to one process without printing it.\n"
        "If the operator really wants it, the command carries the tag [SECRET-AUTHORIZED reason=...] (logged, not authenticated). "
        "Session kill-switch: %s=1\n" % (why, DISABLE_ENV)
    )
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)  # fail-open: a broken gate never blocks the work
