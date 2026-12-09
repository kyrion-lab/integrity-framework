#!/usr/bin/env python3
"""claim-evidence-gate.py -- Stop hook: a "fixed / done / tests pass" claim needs a check behind it.

WHY: an agent that ends its turn with "fixed", "deployed" or "all tests pass"
while no verification command ran in the recent past is reporting a belief, not
a measurement. This gate reads the final message; if it states a result and the
last LOOKBACK transcript events hold no verification command (a test run, a
curl, a status, a diff, a listing...), it says so.

Default: WARN (message on stderr, exit 0). HARNESS_CLAIM_EVIDENCE_BLOCK=1 makes
it exit 2 so the agent must show the output or reword. A second Stop in a row
(`stop_hook_active`) always passes, so it can never loop. Fail-open everywhere.
Disarm (one session): HARNESS_CLAIM_EVIDENCE_GATE_DISABLE=1
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, os.pardir, os.pardir, os.pardir, "core", "common"))
try:
    from _hook import gate_stat, read_stdin_json
    from _transcript import assistant_text_blocks, load_transcript
except Exception:
    sys.exit(0)  # fail-open: a broken helper must never block the work

HOOK = "claim-evidence"
DISABLE_ENV = "HARNESS_CLAIM_EVIDENCE_GATE_DISABLE"
BLOCK_ENV = "HARNESS_CLAIM_EVIDENCE_BLOCK"
LOOKBACK = 100

CLAIM_RE = re.compile(
    r"\b(?:"
    r"(?:is|are|now|it's)\s+(?:fixed|working|live|deployed|green|resolved)"
    r"|(?:fixed|resolved|deployed|shipped|verified|confirmed|validated)\s*[.!:]"
    r"|all\s+(?:tests?|checks?)\s+(?:pass|passed|green)|tests?\s+(?:pass|passed|are\s+green)"
    r"|\d+\s*/\s*\d+\s+(?:tests?\s+)?pass(?:ed|ing)?|\d+\s+(?:tests?\s+)?pass(?:ed|ing)\b"
    r"|works\s+(?:now|correctly|as\s+expected)"
    r"|(?:c'est|ça\s+marche|ca\s+marche)\s+(?:corrigé|réglé|réparé|fait|bon)"
    r"|corrigé|réparé|déployé|tous\s+les\s+tests\s+passent"
    r")",
    re.IGNORECASE,
)

# A command that measures something. Deliberately broad: the gate asks "did you
# look at all", not "was the look the right one".
EVIDENCE_RE = re.compile(
    r"\b(?:pytest|unittest|py_compile|bash\s+-n|npm\s+(?:run\s+)?test|cargo\s+test|go\s+test|make\s+test"
    r"|curl|systemctl\s+(?:status|is-active)|journalctl|git\s+(?:diff|status|log|show)"
    r"|diff|grep|cat|head|tail|ls|stat|wc|sha256sum|test\s+-[fde])\b"
)

CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
QUOTE_RE = re.compile(r"^\s*>.*$", re.MULTILINE)


def final_text(data, events):
    t = data.get("last_assistant_message")
    if isinstance(t, str) and t.strip():
        return t
    for ev in reversed(events):
        if ev.get("type") == "assistant":
            t = assistant_text_blocks(ev)
            if t.strip():
                return t
    return ""


def has_evidence(events):
    for ev in events[-LOOKBACK:]:
        if ev.get("type") != "assistant":
            continue
        content = (ev.get("message") or {}).get("content")
        for b in content if isinstance(content, list) else []:
            if (isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Bash"
                    and EVIDENCE_RE.search((b.get("input") or {}).get("command", ""))):
                return True
    return False


def main():
    if os.environ.get(DISABLE_ENV) == "1":
        gate_stat(HOOK, "skip-disabled")
        sys.exit(0)
    data = read_stdin_json()
    if data.get("stop_hook_active"):
        gate_stat(HOOK, "skip-stop-active")
        sys.exit(0)
    events = load_transcript(data.get("transcript_path"), limit=200)
    text = final_text(data, events)
    if not text:
        gate_stat(HOOK, "skip-no-text")
        sys.exit(0)
    text = QUOTE_RE.sub("", INLINE_CODE_RE.sub("", CODE_FENCE_RE.sub("", text)))
    m = CLAIM_RE.search(text)
    if not m:
        gate_stat(HOOK, "pass")
        sys.exit(0)
    if has_evidence(events):
        gate_stat(HOOK, "pass-evidenced")
        sys.exit(0)
    msg = ("claim-evidence-gate: the final message states a result (\"%s\") but no verification "
           "command ran in the recent past. Run the check and show its real output, or reword "
           "without claiming the result. (Disarm for this session: %s=1.)" % (m.group(0), DISABLE_ENV))
    print(msg, file=sys.stderr)
    if os.environ.get(BLOCK_ENV) == "1":
        gate_stat(HOOK, "block", pattern=m.group(0))
        sys.exit(2)
    gate_stat(HOOK, "warn", pattern=m.group(0))
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
