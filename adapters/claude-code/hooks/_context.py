"""_context.py: current context size of a Claude Code transcript (JSONL), shared by the token-budget gates."""
import json
import os


def context_of(path):
    """Context of the last assistant message with a usage block, or None. Reads the tail, widening the
    window until a usage is found (one tool result can weigh megabytes)."""
    size = os.path.getsize(path)
    window = 262_144
    while True:
        start = max(0, size - window)
        with open(path, "rb") as h:
            h.seek(start)
            lines = h.read().split(b"\n")
        if start > 0:
            lines = lines[1:]  # the first line is cut
        for raw in reversed(lines):
            if b'"usage"' not in raw:
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            msg = d.get("message") if isinstance(d, dict) else None
            use = msg.get("usage") if isinstance(msg, dict) else None
            if d.get("type") == "assistant" and isinstance(use, dict):
                return sum(int(use.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                          "cache_creation_input_tokens"))
        if start == 0 or window >= 67_108_864:
            return None
        window *= 4
