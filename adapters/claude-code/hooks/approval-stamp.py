#!/usr/bin/env python3
"""approval-stamp: the human's side of approval-gate.py. Run it in YOUR terminal, not through the agent.

  approval-stamp.py list                 pending requests (the panel)
  approval-stamp.py readback <id>        the exact command, in plain words, no decision
  approval-stamp.py approve <id>         read the command back, retype the id, then sign
  approval-stamp.py deny <id>            drop the request

The signature is made by `ssh-keygen -Y sign` with the key named by HARNESS_APPROVAL_SIGNING_KEY. Point it
at an `ed25519-sk` key and every approval needs a physical touch (YubiKey). The matching public key goes
in the allowed_signers file as `approver <public key>`.

Environment: HARNESS_APPROVAL_DIR, HARNESS_APPROVAL_SIGNING_KEY, HARNESS_APPROVAL_TTL (seconds, default 600),
HARNESS_APPROVAL_YES=1 (skip the retyping: for tests only).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "core", "common"))
from _hook import STATE_DIR  # noqa: E402

NAMESPACE = "harness-approval"


def base() -> str:
    return os.environ.get("HARNESS_APPROVAL_DIR") or os.path.join(STATE_DIR, "approval")


def pending() -> list:
    d = os.path.join(base(), "pending")
    out = []
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        try:
            with open(os.path.join(d, name), encoding="utf-8") as h:
                out.append(json.load(h))
        except Exception:
            continue
    return out


def find(prefix: str):
    hits = [r for r in pending() if r["sha256"].startswith(prefix)]
    return hits[0] if len(hits) == 1 and prefix else None


def readback(rec: dict) -> None:
    print("The agent wants to run, in %s:" % rec["cwd"])
    print("    %s" % rec["command"])
    print("It matched the risky gesture: %s" % rec["matched"])
    print("Request id: %s" % rec["sha256"][:12])


def sign(rec: dict) -> int:
    key = os.environ.get("HARNESS_APPROVAL_SIGNING_KEY")
    if not key:
        print("HARNESS_APPROVAL_SIGNING_KEY is not set: nothing to sign with", file=sys.stderr)
        return 2
    expires = int(time.time()) + min(int(os.environ.get("HARNESS_APPROVAL_TTL", "600")), 600)  # the gate caps at 600 s anyway
    msg = ("%s sha256=%s expires=%d\n" % (NAMESPACE, rec["sha256"], expires)).encode()
    with tempfile.TemporaryDirectory() as tmp:
        res = subprocess.run(["ssh-keygen", "-Y", "sign", "-f", key, "-n", NAMESPACE],
                             input=msg, capture_output=True, timeout=120)
        if res.returncode != 0:
            print("signing failed: %s" % res.stderr.decode(errors="replace").strip(), file=sys.stderr)
            return 2
        sig = res.stdout.decode()
    out = os.path.join(base(), "granted")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, rec["sha256"] + ".json"), "w", encoding="utf-8") as h:
        json.dump({"sha256": rec["sha256"], "expires": expires, "signature": sig}, h)
    print("approved for %d s (single use)" % (expires - int(time.time())))
    return 0


def main(argv: list) -> int:
    if len(argv) < 2 or argv[1] not in ("list", "readback", "approve", "deny"):
        print(__doc__)
        return 2
    if argv[1] == "list":
        for r in pending():
            print("%s  %s  %s" % (r["sha256"][:12], r["matched"], r["cwd"]))
        return 0
    rec = find(argv[2]) if len(argv) > 2 else None
    if not rec:
        print("no single pending request matches", file=sys.stderr)
        return 2
    readback(rec)
    if argv[1] == "readback":
        return 0
    if argv[1] == "deny":
        os.remove(os.path.join(base(), "pending", rec["sha256"] + ".json"))
        print("denied")
        return 0
    if os.environ.get("HARNESS_APPROVAL_YES") != "1":
        if input("Retype the request id to approve: ").strip() != rec["sha256"][:12]:
            print("not approved")
            return 1
    return sign(rec)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
