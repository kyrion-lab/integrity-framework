#!/usr/bin/env python3
"""claim-evidence-gate.py -- Stop hook: a "fixed / done / tests pass" claim needs a check behind it.

WHY: an agent that ends its turn with "fixed", "deployed" or "all tests pass"
while no verification command ran in the recent past is reporting a belief, not
a measurement. This gate reads the final message; if it states a result and the
last LOOKBACK transcript events hold no verification command (a test run, a
curl, a status, a diff, a listing...), it says so.

Default: WARN (`systemMessage` JSON on stdout, exit 0: the user sees it, the
agent does not; stderr is dropped by the host on exit 0). HARNESS_CLAIM_EVIDENCE_BLOCK=1 makes
it exit 2 (message on stderr, which the agent does receive) so it must show
the output or reword. Evidence = a Bash call that STARTS with a verification
verb and whose result came back without error. A second Stop in a row
(`stop_hook_active`) always passes, so it can never loop. Fail-open everywhere.
Disarm (one session): HARNESS_CLAIM_EVIDENCE_GATE_DISABLE=1
"""
import json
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
    r"|^\s*(?:fixed|resolved|deployed|shipped|verified|confirmed|validated)\s*$"
    r"|all\s+(?:tests?|checks?)\s+(?:pass|passed|green)|tests?\s+(?:pass|passed|are\s+green)"
    r"|\d+\s*/\s*\d+\s+(?:tests?\s+)?pass(?:ed|ing)?|\d+\s+(?:tests?\s+)?pass(?:ed|ing)\b"
    r"|works\s+(?:now|correctly|as\s+expected)"
    r"|(?:c'est|ça\s+marche|ca\s+marche)\s+(?:corrigé|réglé|réparé|fait|bon)"
    r"|corrigé|réparé|déployé|tous\s+les\s+tests\s+passent"
    r")",
    re.IGNORECASE | re.MULTILINE,
)
NEGATION_RE = re.compile(r"\b(?:no|not|never|none|zero|aucun|aucune|pas|jamais)\b|n't|\b0\s+(?:tests?|checks?)", re.IGNORECASE)
SENTENCE_END_RE = re.compile(r"[.!?;\n]")

# A command that measures something. Deliberately broad: the gate asks "did you
# look at all", not "was the look the right one".
EVIDENCE_RE = re.compile(
    r"^(?:\w+=\S*\s+)*(?:sudo\s+)?(?:python3?\s+-m\s+)?(?:pytest|unittest|py_compile|bash\s+-n|npm\s+(?:run\s+)?test|cargo\s+test|go\s+test|make\s+test"
    r"|curl|systemctl\s+(?:status|is-active)|journalctl|git\s+(?:diff|status|log|show)"
    r"|diff|grep|cat|head|tail|ls|stat|wc|sha256sum|test\s+-[fde])\b"
)
SEGMENT_SPLIT_RE = re.compile(r"&&|\|\||[;|\n]")
FAILED_OUTPUT_RE = re.compile(r"command not found|permission denied|no such file or directory", re.IGNORECASE)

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


def _is_evidence_command(cmd):
    return any(EVIDENCE_RE.search(seg.strip()) for seg in SEGMENT_SPLIT_RE.split(cmd or ""))


def _result_text(block):
    c = block.get("content")
    if isinstance(c, list):
        return "\n".join(x.get("text", "") for x in c if isinstance(x, dict))
    return c if isinstance(c, str) else ""


def has_evidence(events):
    """A Bash call whose command starts with a verification verb AND whose
    tool_result came back, not flagged is_error, not 'not found / denied'."""
    window = events[-LOOKBACK:]
    results = {}
    for ev in window:
        content = (ev.get("message") or {}).get("content")
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                results[b.get("tool_use_id")] = b
    for ev in window:
        if ev.get("type") != "assistant":
            continue
        content = (ev.get("message") or {}).get("content")
        for b in content if isinstance(content, list) else []:
            if not (isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Bash"):
                continue
            if not _is_evidence_command((b.get("input") or {}).get("command", "")):
                continue
            r = results.get(b.get("id"))
            if r and not r.get("is_error") and not FAILED_OUTPUT_RE.search(_result_text(r)):
                return True
    return False


def find_claim(text):
    """First claim not negated earlier in its own sentence ("No tests passed")."""
    for m in CLAIM_RE.finditer(text):
        head = text[:m.start()]
        ends = list(SENTENCE_END_RE.finditer(head))
        sentence_head = head[ends[-1].end():] if ends else head
        if NEGATION_RE.search(sentence_head) or re.match(r"\s*0\s", m.group(0)):
            continue
        if NEGATION_RE.search(m.group(0)):
            continue
        return m
    return None


def main():
    if os.environ.get(DISABLE_ENV) == "1":
        gate_stat(HOOK, "skip-disabled")
        sys.exit(0)
    data = read_stdin_json()
    if data.get("stop_hook_active"):
        gate_stat(HOOK, "skip-stop-active")
        sys.exit(0)
    tp = data.get("transcript_path")
    events = load_transcript(tp, limit=200)
    if not (tp and os.path.isfile(tp)) and not events:
        gate_stat(HOOK, "skip-no-transcript")  # cannot verify: fail-open, never refuse blind
        sys.exit(0)
    text = final_text(data, events)
    if not text:
        gate_stat(HOOK, "skip-no-text")
        sys.exit(0)
    text = QUOTE_RE.sub("", INLINE_CODE_RE.sub("", CODE_FENCE_RE.sub("", text)))
    m = find_claim(text)
    if not m:
        gate_stat(HOOK, "pass")
        sys.exit(0)
    if has_evidence(events):
        gate_stat(HOOK, "pass-evidenced")
        sys.exit(0)
    msg = ("claim-evidence-gate: the final message states a result (\"%s\") but no verification "
           "command ran in the recent past. Run the check and show its real output, or reword "
           "without claiming the result. (Disarm for this session: %s=1.)" % (m.group(0), DISABLE_ENV))
    if os.environ.get(BLOCK_ENV) == "1":
        print(msg, file=sys.stderr)
        gate_stat(HOOK, "block", pattern=m.group(0))
        sys.exit(2)
    print(json.dumps({"systemMessage": msg}))
    gate_stat(HOOK, "warn", pattern=m.group(0))
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
