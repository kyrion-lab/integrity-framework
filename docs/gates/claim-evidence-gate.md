# claim-evidence-gate

Stop hook. Warns by default (exit 0, message on stderr); exits 2 when
`HARNESS_CLAIM_EVIDENCE_BLOCK=1`. Fail-open everywhere. Every execution logs
one line to the gate-stats journal (`pass`, `pass-evidenced`, `warn`, `block`,
`skip-disabled`, `skip-stop-active`, `skip-no-text`).

## What it does

When the agent ends its turn, the final message is read. If it states a
result ("fixed", "deployed", "all tests pass", "works now", "corrigé",
"réparé"...) and none of the last 100 transcript events holds a Bash
verification command (a test run, `curl`, a status, a diff, a listing...), the
gate says so: run the check and show the real output, or reword without
claiming the result.

Text inside code fences, inline code and block quotes is not read: quoting
the word "fixed" is not claiming it.

## What it does NOT do

- It does not judge the check. Any command in its list counts, including `ls`.
  The question it asks is "did you look at all", not "was it the right look".
  A claim backed by a sub-agent's report passes if any listed command ran.
- It is a pattern list: a result stated in other words is not seen.
- It does not reopen a promise that was not kept. For that, see the
  Promised-Fix layer, which arms a measured probe per problem.

## Escape and disarm

A second Stop in a row (`stop_hook_active`) always passes, so block mode can
never loop. Disarm for one session: `HARNESS_CLAIM_EVIDENCE_GATE_DISABLE=1`.

## Known limits

- Evidence is looked up in the transcript as written to disk; a very fresh
  tool call may not be there yet, which can warn on a claim that was in fact
  checked. Warn mode makes that cheap; block mode is a deliberate choice.
- The final message is read from the Stop payload (`last_assistant_message`)
  when the host provides it, else from the last assistant event of the
  transcript, which can lag one turn behind.
- English and French claim vocabulary only.
