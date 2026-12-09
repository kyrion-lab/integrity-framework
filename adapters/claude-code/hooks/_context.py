"""_context.py: helpers shared by the token-budget gates: the current context size of a Claude Code transcript
(JSONL), and a quote-aware split of a Bash command line into simple commands."""
import json
import os
import shlex


def simple_commands(cmd):
    """Split a Bash command line into simple commands (lists of words), honouring quotes: `;` `&` `|` `(` `)`
    and an unquoted newline separate commands; the same characters inside quotes are plain text. Returns None
    when the line does not parse (unbalanced quote): the caller decides."""
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()\n")
        lex.whitespace = " \t\r"
        lex.whitespace_split = True
        words = list(lex)
    except ValueError:
        return None
    out, cur = [], []
    for w in words:
        if w and set(w) <= set(";&|()\n"):
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(w)
    if cur:
        out.append(cur)
    return out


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
            if not isinstance(d, dict):
                continue
            msg = d.get("message")
            use = msg.get("usage") if isinstance(msg, dict) else None
            if d.get("type") == "assistant" and isinstance(use, dict):
                return sum(int(use.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens",
                                                          "cache_creation_input_tokens"))
        if start == 0 or window >= 67_108_864:
            return None
        window *= 4
