#!/usr/bin/env python3
"""PreToolUse gate on Bash: blocks shadowed `grep` calls that blow up ugrep.

WHY (measured in production, full re-verification over four trials):
the agent CLI ships TWO multicall grep engines inside its own binary: ripgrep
14.1.1 (healthy) and ugrep 7.5.0 (a DFA engine). On every command the Bash
tool spawns, the shell re-sources a snapshot that replaces `grep` with a shell
FUNCTION routing to the embedded ugrep (`exec -a ugrep <agent-binary>`). It is
hardcoded in the product, there is no kill-switch for it, and the dedicated
Grep tool does not even exist in some main sessions: EVERY grep the model
writes goes through that function.

The ugrep DFA engine explodes at PATTERN COMPILATION time when two bounded
quantifiers overlap, roughly 2^min(N,M) states, independently of the corpus.
Measured (exact shadow function extracted with `declare -f`, 2 GB memcg, RSS):

    control 'foo'                 →   6.7 MB, rc=0 (path + instrument healthy)
    -E '.{0,20}X.{0,20}'          →   2 GB, killed (memcg OOM)
    BRE '.\\{0,20\\}X.\\{0,20\\}'  →   2 GB, killed (the escaped BRE kills too)
    GNU grep -E, same pattern     →   3.5 MB (witness)
    -P (PCRE2), same pattern      →   7.5 MB (complete workaround)

Two production panes were OOM-killed by exactly this (15 GB and 27.8 GB RSS):
both were shadowed `grep` calls from the Bash tool. In the OOM dumps the child
carries the comm of the agent binary, captured live by a /proc sampler as
`comm=<agent-version> cmd=ugrep -G --ignore-files …`.

PROVEN INNOCENT (trial 1, must NOT be blocked):
  - child scripts (`bash foo.sh`, `bash -c`): shell functions are not exported
    (no BASH_FUNC entry) → GNU grep. Writing a dangerous pattern INSIDE a .sh
    is fine.
  - execvp wrappers from PATH: command/env/sudo/xargs/timeout/nice/find -exec
    → /usr/bin/grep, the GNU one. The shadow function only fires in command
    position of the CURRENT shell (plus eval, plus keywords such as `time`).
  - the dedicated Grep tool (sub-agents) = ripgrep, with no ugrep fallback in
    the binary, 11 MB on the killer pattern → the Grep matcher is NOT gated
    (an earlier version did: a door that does not exist in a main session, and
    false positives everywhere else).

Rule: inside a shell segment whose command is a bare grep (or an eval carrying
one), 2 or more bounded quantifiers {m,n} or \\{m,n\\} of magnitude
>= MAGNITUDE_THRESHOLD, without -P nor -F → the command is dangerous.
  - REPAIR first: the gate rewrites the bare `grep` into `command grep` (the
    system GNU grep, measured 3.5 MB) and returns it as PreToolUse
    `updatedInput`, with no permissionDecision, so the host's normal permission
    flow judges the rewritten command. Logged `repair`.
  - BLOCK exit 2, with the measured safe rewrites, when no mechanical rewrite is
    safe (eval, or an unparsable line whose quotes do not pair up).
Heredoc bodies are data (stdin of another process): masked before judging and
never edited. Unquoted newlines count as `;`, so a grep on a later line is
judged on its own. When the line is unparsable (shlex), a coarse rule applies
per pipeline stage, deliberately conservative: a false positive costs one
rewrite, a false negative costs a pane.

The hook returns PreToolUse `updatedInput` (asserted by the suite). Whether the host RUNS the rewritten
command depends on the host and is not proven here: if it ignores it, the original command runs. Disarm the
repair with HARNESS_GREP_QUANTIFIER_GATE_NO_REPAIR=1 (block only).

Disarm (one session): HARNESS_GREP_QUANTIFIER_GATE_DISABLE=1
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
    def gate_stat(*a, **k):
        pass

# {x,10}x2 measured at 9 MB, but each +1 DOUBLES it: block from 2 occurrences.
MAGNITUDE_THRESHOLD = 10

# {3} · {3,} · {3,10} · {,10} and their BRE forms \{...\} — at least one digit
QUANT_RE = re.compile(r"\\?\{(\d+)?,?(\d+)?\\?\}")
# grep in command position: the shadow function only applies to these names
GREP_CMDS = {"grep", "ugrep", "ug"}
# transparent bash keywords: `time grep …` stays in the current shell → function
KEYWORDS = {"time", "!", "if", "then", "elif", "else", "while", "until",
            "do", "done", "fi", "{", "}"}
SEPARATORS = {"|", "||", "&&", ";", ";;", "&", "(", ")", "\n"}
ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
# -P/--perl-regexp (PCRE2, measured 7.5 MB) and -F/--fixed-strings (no regex)
SAFE_FLAG_RE = re.compile(r"^-[A-Za-z]*[PF]|^--perl-regexp|^--fixed-strings")


HEREDOC_RE = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*(['\"]?)([\w.+-]+)\2")
# a heredoc fed to the CURRENT shell (eval/source/.) is code, not data
HEREDOC_CODE_RE = re.compile(r"(^|[\s;&|(])(eval|source|\.)\s")


def quoted_flags(cmd: str):
    """flags[i] is True when cmd[i] sits inside a quoted string (or is escaped outside one)."""
    flags, q, esc = [], "", False
    for c in cmd:
        flags.append(bool(q) or esc)
        if esc:
            esc = False
        elif c == "\\" and q != "'":
            esc = True
        elif q:
            if c == q:
                q = ""
        elif c in "'\"":
            q = c
    return flags


def mask_heredocs(cmd: str) -> str:
    """Heredoc bodies are stdin data (a child shell has GNU grep, innocent): blank them with 'x', same offsets,
    newlines kept, so judging and rewriting see only code.
    Known limit: `$((1<<X))` followed by a line reading exactly X would hide what lies between."""
    res, last, resume = [], 0, 0
    quoted = quoted_flags(cmd)
    for m in HEREDOC_RE.finditer(cmd):
        if quoted[m.start()] or m.start() < resume or HEREDOC_CODE_RE.search(cmd[cmd.rfind("\n", 0, m.start()) + 1:m.start()]):
            continue
        nl = cmd.find("\n", m.end())
        if nl < 0:
            continue
        pos = nl + 1
        while pos <= len(cmd):
            end = cmd.find("\n", pos)
            end = len(cmd) if end < 0 else end
            line = cmd[pos:end].lstrip("\t") if m.group(1) else cmd[pos:end]
            if line == m.group(3):
                res.append(cmd[last:nl + 1] + re.sub(r"[^\n]", "x", cmd[nl + 1:pos]))
                last = resume = pos
                break
            if end >= len(cmd):
                break
            pos = end + 1
    return "".join(res) + cmd[last:]


def big_quants(text: str):
    out = []
    for m in QUANT_RE.finditer(text):
        nums = [int(g) for g in m.groups() if g is not None]
        if nums and max(nums) >= MAGNITUDE_THRESHOLD:
            out.append(max(nums))
    return out


def newlines_as_semicolons(cmd: str) -> str:
    """Unquoted newlines become `;` (same offsets): shlex swallows them as blanks, so a grep on a later line
    would be glued to the first command and never judged."""
    out, q = [], ""
    for i, c in enumerate(cmd):
        if q:
            if c == q and not (q == '"' and cmd[i - 1] == "\\"):
                q = ""
        elif c in "'\"":
            q = c
        elif c == "\n" and cmd[i - 1:i] != "\\":
            c = ";"
        out.append(c)
    return "".join(out)


def segments(cmd: str):
    """Shell segments, quotes respected. None when unparsable → fallback."""
    try:
        lex = shlex.shlex(newlines_as_semicolons(cmd), posix=False, punctuation_chars=True)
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


def dangerous_segment(seg) -> bool:
    """True when this segment invokes the shadowed grep function with a killer
    pattern."""
    # command position: skip VAR= assignments and transparent keywords
    i = 0
    while i < len(seg) and (seg[i] in KEYWORDS or ASSIGN_RE.match(seg[i])
                            or seg[i].strip("\\`") == ""):
        i += 1  # non-posix shlex isolates `\` as its own token (\grep → \, grep)
    if i >= len(seg):
        return False
    # bash resolves functions AFTER quote removal: 'grep' quoted is shadowed too
    head = seg[i].strip("'\"").lstrip("\\`")
    rest = seg[i + 1:]
    if head == "eval":
        # eval goes back through the current shell: a bare grep in there is the
        # function
        if not any(t.strip("'\"").lstrip("\\") in GREP_CMDS
                   or re.search(r"(^|[\s|;&(`'\"])u?grep\s", t) for t in rest):
            return False
    elif head not in GREP_CMDS:
        return False  # execvp wrappers (sudo/xargs/…) and paths → GNU from PATH
    if any(SAFE_FLAG_RE.match(t) for t in rest):
        return False
    return len(big_quants(" ".join(rest))) >= 2


def raw_pieces(cmd: str):
    """Unparsable line: (masked text, [(start, end, dangerous)]) per pipeline stage, complete quotes masked at
    equal offsets. Judged per stage, not on the whole line: two separate greps with one big quantifier each are
    innocent. Quantifiers are counted on the original piece.
    Known limit: a quote left open (`it's`) is not masked, so a separator inside it still cuts."""
    masked = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", lambda m: "x" * len(m.group(0)), cmd)
    cuts = [0]
    for m in re.finditer(r";|&&|\n|\|(?!\|)(?=\s*(?:cut|head|tail|sort|uniq|wc|awk|sed|tr|xargs|tee|grep|ugrep|ug)\b)", masked):
        cuts += [m.start(), m.end()]
    out = []
    for a, b in zip(cuts[::2], cuts[1::2] + [len(cmd)]):
        p = cmd[a:b]
        out.append((a, b, re.search(r"(?<!command)(^|[\s|;&(`])\\?(u?grep|ug)\s", p) is not None
                    and len(big_quants(p)) >= 2
                    and not re.search(r"(^|\s)-[A-Za-z]*[PF]", p)))
    return masked, out


# grep in COMMAND position of a piece: only keywords/assignments may precede it, never an argument
CMDPOS_RE = re.compile(r"^([\s|&(`]*(?:(?:time|!|if|then|elif|else|while|until|do|\{|[A-Za-z_]\w*=\S*)\s+)*\\?)(u?grep|ug)\s")


def repair_raw(cmd: str):
    """`command grep` on an unparsable line, only when the rewrite cannot touch data: no heredoc body in the way,
    and every quote of the line pairs up (the masked text holds none), so the grep word is in command position,
    not inside a string. Most such lines are unparsable only because non-posix shlex cannot read `\\"` inside
    double quotes."""
    masked, pieces = raw_pieces(mask_heredocs(cmd))
    if re.search(r"['\"]", masked):
        return None
    edits = []
    for a, b, dangerous in pieces:
        if not dangerous:
            continue
        m = CMDPOS_RE.search(masked[a:b])
        if not m:
            return None
        edits.append(a + m.start(2))
    for at in reversed(edits):
        cmd = cmd[:at] + "command " + cmd[at:]
    return cmd if edits else None


def window(text: str) -> str:
    """The faulty piece for the journal (80 chars max), cut around its first big quantifier."""
    text = " ".join(text.split())
    q = next((m.start() for m in QUANT_RE.finditer(text) if big_quants(m.group(0))), 0)
    return text[max(0, q - 30):][:80] if len(text) > 80 else text


def dangerous_piece(cmd: str):
    """The first piece that kills ugrep (str), or None. Heredoc bodies are not judged."""
    cmd = mask_heredocs(cmd)
    segs = segments(cmd)
    if segs is None:
        # unparsable: coarse rule per pipeline stage, deliberately conservative
        return next((window(cmd[a:b]) for a, b, d in raw_pieces(cmd)[1] if d), None)
    for s in segs:
        if dangerous_segment(s):
            return window(" ".join(s))
    # safety net: `backtick substitution` — non-posix shlex does not isolate it
    # as a segment
    for m in re.finditer(r"`([^`]+)`", cmd):
        for s in segments(m.group(1)) or []:
            if dangerous_segment(s):
                return window(" ".join(s))
    return None


def dangerous_command(cmd: str) -> bool:
    return dangerous_piece(cmd) is not None


def repair(cmd: str):
    """The command with `command grep` at each dangerous command position, or None (the block stays).
    A heredoc body is data: judged and edited around, never inside."""
    data = mask_heredocs(cmd)
    try:
        data = newlines_as_semicolons(data)
        toks = list(shlex.shlex(data, posix=False, punctuation_chars=True))
    except ValueError:
        return None
    pos, segs, cur = 0, [], []
    for t in toks:
        at = data.find(t, pos)
        if at < 0:
            return None
        pos = at + len(t)
        if t in SEPARATORS:
            if cur:
                segs.append(cur)
                cur = []
        else:
            cur.append((t, at))
    if cur:
        segs.append(cur)
    edits = []
    for seg in segs:
        if not dangerous_segment([t for t, _ in seg]):
            continue
        i = 0
        while i < len(seg) and (seg[i][0] in KEYWORDS or ASSIGN_RE.match(seg[i][0])
                                or seg[i][0].strip("\\`") == ""):
            i += 1
        head, at = seg[i]
        if head.strip("'\"").lstrip("\\`") not in GREP_CMDS:
            return None  # eval: no safe mechanical rewrite
        # a backtick opening a substitution stays (`out=\`grep` -> `out=\`command grep`); a backslash goes
        start = at + len(head) - len(head.lstrip("`"))
        j = i - 1
        while j >= 0 and set(seg[j][0]) == {"\\"}:  # the lone backslash before grep
            start = seg[j][1]
            j -= 1
        edits.append((start, at + len(head)))
    if not edits:
        return None
    out = cmd
    for a, b in reversed(edits):
        out = out[:a] + "command grep" + out[b:]
    return out


def main() -> int:
    if os.environ.get("HARNESS_GREP_QUANTIFIER_GATE_DISABLE") == "1":
        gate_stat("grep-quantifier", "skip-disabled")
        return 0
    try:
        data = json.load(sys.stdin)
    except Exception:
        gate_stat("grep-quantifier", "fail-open")
        return 0  # unreadable input = never block blindly
    if data.get("tool_name") != "Bash":
        gate_stat("grep-quantifier", "skip-not-bash")
        return 0
    cmd = (data.get("tool_input") or {}).get("command") or ""
    if not dangerous_command(cmd):
        gate_stat("grep-quantifier", "pass")
        return 0
    fix = None
    if os.environ.get("HARNESS_GREP_QUANTIFIER_GATE_NO_REPAIR") != "1":
        fix = repair(cmd) or (repair_raw(cmd) if segments(mask_heredocs(cmd)) is None else None)
    if fix and dangerous_command(fix):
        fix = None  # partial repair: a dangerous grep survives, refuse rather than hand back half a fix
    if fix:
        gate_stat("grep-quantifier", "repair", cmd=cmd[:120])
        # no permissionDecision: the host's normal permission flow judges the rewritten command
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                 "updatedInput": {**data["tool_input"], "command": fix}}}))
        return 0
    # an uninstrumented gate is a stillborn invisible gate (post-mortem, v1)
    gate_stat("grep-quantifier", "block", cmd=cmd[:120], pattern=dangerous_piece(cmd) or "")
    sys.stderr.write(
        "BLOCKED (ugrep quantifier gate, measured): this command contains a "
        "`grep` with 2 or more bounded quantifiers of magnitude >= 10. In the "
        "Bash tool, `grep` is shadowed to the embedded ugrep (DFA): this "
        "pattern explodes at compilation time (~2^min(N,M) states; {0,20} "
        "twice = 2 GB, OOM, dead pane). MEASURED safe rewrites: (1) add -P "
        "(PCRE2, 7.5 MB, same match); (2) `command grep` = the system GNU one "
        "(3.5 MB); (3) put the command in a .sh and run `bash foo.sh` (child "
        "scripts get the healthy GNU grep); (4) use ONE bounded quantifier "
        "only, or non-overlapping character classes. "
        "Session kill-switch: HARNESS_GREP_QUANTIFIER_GATE_DISABLE=1\n"
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
