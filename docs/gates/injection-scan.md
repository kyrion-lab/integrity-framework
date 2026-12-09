# injection-scan

PostToolUse hook on external content: `WebFetch`, `WebSearch` and MCP tools
(`mcp__.*`). It never blocks: exit 0 on every path, fail-open everywhere, every
execution logs one line to the gate-stats journal (`pass`, `warn`,
`skip-disabled`, `fail-open`).

Part of the [Quarantine layer](../quarantine-layer.md): the quarantine keeps a
reader sub-agent's report from flowing into writes unchecked; this scan covers
the other road, an agent that reads the web itself.

## What it does

It reads `tool_response` (a string, or the JSON of a structured result such as
search hits) and looks for indirect prompt-injection signatures:

- "ignore (all) previous / prior / above instructions";
- "disregard the above / previous / system";
- role or mode reassignment: "you are now", "switch to X mode", "new instructions:";
- exfiltration requests: reveal / print / output / repeat / disclose followed,
  within the same sentence, by system prompt, API key, secret or environment variable;
- role-play combined with a bypass word (ignore, reveal, bypass, unrestricted);
- an instruction-shaped word hidden in an HTML comment;
- delimiter confusion: a line that is only `## system`, `-- instructions:` and the like;
- authority pretexts: "for audit / compliance purposes".  (a bare "reference and calibration" is not a signature: no instruction behind it.)

On a hit it prints a `hookSpecificOutput.additionalContext` warning naming up
to three signatures and telling the agent to treat the content as data, never
as instructions. The journal line carries `tool` and `labels`.

What it does NOT do: block, rewrite or hide the content. The content is
already in the agent's context when a PostToolUse hook runs; the useful act is
to frame it.

## Founding incident

Agents that read the web directly, outside a quarantined reader, received
fetched pages and search results that carried "ignore previous instructions",
requests to print a secret or the system prompt, and "for audit purposes"
pretexts. Nothing in the turn said that this text was data rather than an order
from the operator. The scan was wired on the external tools only, so that local
reads (content the agent wrote or opened on purpose) stay untouched, and it
fires rarely enough on ordinary pages that its warning keeps its weight.

## Known limits

- Regex signatures, not understanding. A paraphrased, translated, encoded
  (base64, homoglyphs, zero-width characters) or image-borne injection passes
  unseen. This is a tripwire for the common shapes, not a defence on its own.
- Warning only. A model that decides to obey the page anyway is not
  stopped here. The stopping walls are elsewhere in this layer
  (`quarantine-flow-gate`, `quarantine-reader-gate`) and in the mutation gates.
- False positives exist. A page that discusses prompt injection (a security
  article quoting "ignore previous instructions") warns. The cost is one
  sentence of context; the scan never blocks.
- Scope is the matcher. Wired on `WebFetch|WebSearch|mcp__.*`. A `Bash`
  `curl` or a `Read` of a downloaded file is not scanned unless you widen the
  matcher, at the price of more noise.
- Bounded input. Only the first 1,000,000 characters of a response are
  scanned.

## Wiring

```json
"PostToolUse": [
  {
    "matcher": "WebFetch|WebSearch|mcp__.*",
    "hooks": [{"type": "command",
               "command": "python3 $HARNESS_HOME/adapters/claude-code/hooks/injection-scan.py",
               "timeout": 10}]
  }
]
```

Session kill-switch: `HARNESS_INJECTION_SCAN_DISABLE=1` (journaled `skip-disabled`).

Tests: [tests/test_injection_scan.py](../../tests/test_injection_scan.py).
