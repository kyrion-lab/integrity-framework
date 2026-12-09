#!/usr/bin/env python3
"""PreToolUse gate on Bash: a risky command (production, money, destructive) runs only after a HUMAN
approval that the agent cannot forge.

Panel / Readback / Key, in three lines:
- Panel: on refusal the gate files a pending request; the human lists and decides with approval-stamp.py.
- Readback: the refusal tells the agent to read the exact command back to the human in plain words
  BEFORE asking; approval-stamp.py prints it again and makes the human retype the request id.
- Key: the approval is an SSH signature (ssh-keygen -Y sign) over the command hash and an expiry. With an
  `ed25519-sk` key the signature needs a physical touch; the agent holds no such key and cannot sign.

An approval is bound to the exact command (sha256 of the exact text, no trimming), expires (600 s at most: the gate
caps any longer signed lifetime) and is consumed by the first run it lets through (the exact verified record is
moved to `used/` and its hash is kept there, so the same record is never accepted twice).

Environment:
- HARNESS_APPROVAL_PATTERNS   extra risky patterns, one regex per line (matched at the start of a simple
                              command, after sudo/env/VAR=x prefixes); added to the built-in list
- HARNESS_APPROVAL_SIGNERS    allowed_signers file (default: $HARNESS_STATE_DIR/approval/allowed_signers)
- HARNESS_APPROVAL_DIR        approvals directory (default: $HARNESS_STATE_DIR/approval)

Disarm (one session): HARNESS_APPROVAL_GATE_DISABLE=1
Exit 2 = block. Fail-open on a crash or an unreadable payload; a risky command with no valid approval
(including a missing ssh-keygen or signers file) is a refusal, not a failure.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "core", "common"))
try:
    from _hook import STATE_DIR, gate_stat
    from _context import simple_commands
except Exception:
    sys.exit(0)  # fail-open: a broken helper must never block the work

HOOK = "approval"
DISABLE_ENV = "HARNESS_APPROVAL_GATE_DISABLE"
NAMESPACE = "harness-approval"
IDENTITY = "approver"
PREFIXES = {"sudo", "command", "env", "nice", "nohup", "time", "exec"}
# Bash control words that can sit in front of a command: `if terraform apply`, `while ...; do kubectl delete`.
CONTROL = {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "}", "time"}
MAX_TTL = 600  # hard ceiling, whatever lifetime the signer put in the record
# Production, money, destructive. Deliberately short: extend with HARNESS_APPROVAL_PATTERNS.
BUILTIN = [
    r"terraform\s+(?:\S+\s+)*?(?:apply|destroy)\b",
    r"kubectl\s+(?:\S+\s+)*?(?:delete|apply|replace|drain)\b",
    r"helm\s+(?:\S+\s+)*?(?:upgrade|uninstall|rollback)\b",
    r"(?:npm|pnpm|yarn)\s+publish\b",
    r"cargo\s+publish\b",
    r"twine\s+upload\b",
    r"docker\s+(?:image\s+)?push\b",
    r"gh\s+release\s+(?:create|delete)\b",
    r"(?:aws|gcloud|az)\s+(?:\S+\s+)*?(?:delete|terminate|destroy)\S*",
    r"stripe\s+(?:\S+\s+)*?(?:refunds?|payouts?|charges?)\s+create\b",
    r"(?:psql|mysql|mariadb)\s.*\b(?:drop\s+(?:database|table|schema)|truncate\s+table)\b",
]


def approval_dir() -> str:
    return os.environ.get("HARNESS_APPROVAL_DIR") or os.path.join(STATE_DIR, "approval")


def signers_file() -> str:
    return os.environ.get("HARNESS_APPROVAL_SIGNERS") or os.path.join(approval_dir(), "allowed_signers")


def command_sha(cmd: str) -> str:
    return hashlib.sha256(cmd.encode("utf-8")).hexdigest()


def signed_message(sha: str, expires: int) -> bytes:
    return ("%s sha256=%s expires=%d\n" % (NAMESPACE, sha, expires)).encode()


def patterns() -> list:
    extra = [p.strip() for p in os.environ.get("HARNESS_APPROVAL_PATTERNS", "").split("\n") if p.strip()]
    out = []
    for p in BUILTIN + extra:
        try:
            out.append(re.compile(p, re.I | re.S))
        except re.error:
            continue  # a bad user pattern is ignored, never a crash
    return out


def risky(cmd: str):
    """Returns the matched risky simple command (cut), or None. Quoted text is not a command: only the
    start of a real simple command counts."""
    cmds = simple_commands(cmd)
    if cmds is None:
        return None  # unparsable: fail open
    pats = patterns()
    for words in cmds:
        i = 0
        while i < len(words) and (words[i] in PREFIXES or words[i] in CONTROL or re.match(r"^\w+=", words[i])):
            i += 1
        line = " ".join(words[i:])
        for p in pats:
            if p.match(line):
                return line[:120]
    return None


def valid_approval(sha: str) -> bool:
    """True when a signed, unexpired approval for this exact command exists; the approval is consumed.
    The bytes are read once, those bytes are verified, and exactly those bytes are consumed."""
    base = approval_dir()
    path = os.path.join(base, "granted", sha + ".json")
    try:
        with open(path, "rb") as h:
            raw = h.read()
        rec = json.loads(raw.decode("utf-8"))
        expires = int(rec["expires"])
        sig = str(rec["signature"])
    except Exception:
        return False
    rec_hash = hashlib.sha256(raw).hexdigest()
    used = os.path.join(base, "used")
    final = os.path.join(used, "%s-%s.json" % (sha, rec_hash[:32]))
    now = time.time()
    if rec.get("sha256") != sha or expires < now or expires > now + MAX_TTL or os.path.exists(final):
        return False  # wrong command, expired, lifetime above the ceiling, or this record was already used
    try:
        with tempfile.TemporaryDirectory() as tmp:
            sigpath = os.path.join(tmp, "sig")
            with open(sigpath, "w", encoding="utf-8") as h:
                h.write(sig)
            res = subprocess.run(
                ["ssh-keygen", "-Y", "verify", "-f", signers_file(), "-I", IDENTITY, "-n", NAMESPACE,
                 "-s", sigpath],
                input=signed_message(sha, expires), capture_output=True, timeout=15)
    except Exception:
        return False
    if res.returncode != 0 or expires < time.time():
        return False  # the check can take seconds: the deadline is read again after it
    try:
        os.makedirs(used, exist_ok=True)
        claim = os.path.join(used, ".claim-%s-%d" % (sha, os.getpid()))
        os.replace(path, claim)  # atomic take: nobody else can consume this file now
        with open(claim, "rb") as h:
            taken = h.read()
        if taken != raw or os.path.exists(final):
            os.replace(claim, os.path.join(used, "%s-changed-%d.json" % (sha, time.time_ns())))
            return False  # the file changed after the check, or a replay: refuse, keep the evidence
        os.replace(claim, final)  # single use, recorded by the hash of the verified record
    except OSError:
        return False  # cannot consume: refuse rather than leave a replayable approval
    return True


def file_pending(sha: str, cmd: str, cwd: str, why: str) -> None:
    try:
        d = os.path.join(approval_dir(), "pending")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, sha + ".json"), "w", encoding="utf-8") as h:
            json.dump({"sha256": sha, "command": cmd, "cwd": cwd, "matched": why,
                       "created": int(time.time())}, h)
    except Exception:
        pass


def main() -> int:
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
    if payload.get("tool_name") != "Bash":
        gate_stat(HOOK, "skip-not-bash")
        return 0
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    why = risky(cmd)
    if not why:
        gate_stat(HOOK, "pass")
        return 0
    sha = command_sha(cmd)
    if valid_approval(sha):
        gate_stat(HOOK, "skip-approved", pattern=why)
        return 0
    file_pending(sha, cmd, payload.get("cwd") or os.getcwd(), why)
    gate_stat(HOOK, "block", pattern=why, command=cmd[:120])
    sys.stderr.write(
        "BLOCKED (approval gate): `%s` is a production, money or destructive gesture and needs a human approval.\n"
        "WHY: a gesture that cannot be taken back is not decided by the agent that wants it; the approval is a "
        "signature only the human (or their hardware key) can make.\n"
        "Do this instead: 1. READ BACK to the human, in plain words, what this command will do, to what, and what "
        "cannot be undone. 2. Ask them to run `python3 %s list` then `approve %s` in their own terminal. "
        "3. Re-run the exact same command (any edit needs a new approval; it is valid once, for 10 minutes).\n"
        "Session kill-switch (the human's call): %s=1\n"
        % (why, os.path.join(os.path.dirname(os.path.abspath(__file__)), "approval-stamp.py"), sha[:12], DISABLE_ENV))
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)  # fail-open: a broken gate never blocks the work
