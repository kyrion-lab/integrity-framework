# environ-names-gate

PreToolUse gate on `Bash`. Exit 2 = block, fail-open everywhere, every
execution logs one line to the gate-stats journal (`pass`, `block`, `warn`,
`fail-open`, `skip-disabled`, `skip-not-bash`).

## What it blocks

Any shell command that reads the content of a `/proc/<pid>/environ` file
without reducing it to the variable NAMES in the same pipeline:

- `tr '\0' '\n' < /proc/1234/environ`
- `cat /proc/self/environ`
- `... < /proc/42/environ | sed 's/API_KEY=.*/API_KEY=x/'` (masking one key is
  not a reduction: every other value still prints)
- `... < /proc/42/environ | tee /tmp/env.txt | cut -d= -f1` (the `tee` before
  the reduction keeps a full copy; same for a `>` redirect)

What it does NOT block:

- a pipeline that reduces to names: `| cut -d= -f1`, `| sed 's/=.*//'`,
  `| awk -F= '{print $1}'`, `| grep -o '^[^=]*'`, python `split('=')[0]`;
- a pipeline that only counts or tests: `| wc`, `| grep -c`, `| grep -q`;
- commands that do not read the content: `ls`, `stat`, `test`, `file`;
- prose that names the placeholder `/proc/<pid>/environ` (the `<` is excluded
  from the pid part on purpose).

An unparsable command that mentions an environ file is not blocked: the gate
journals `warn` and injects a one-line reminder through `additionalContext`.

## Founding incident

On 2026-10-05, an agent needed to know whether one variable was set in a running service.
It printed the whole environment of the process with
`tr '\0' '\n' < /proc/<pid>/environ`. A host token was in that environment: it
landed in clear in the tool output, hence in the transcript and the logs.
Only the names were ever needed.

## Legitimate exception path

Reduce in the same command, before any `tee` or redirect:
`tr '\0' '\n' < /proc/<pid>/environ | cut -d= -f1`, or test one variable with
`| grep -c '^NAME='`. If you really need a value, read that one variable from
the service's own configuration, not from the process environment.

Session kill-switch, last: `HARNESS_ENVIRON_NAMES_GATE_DISABLE=1`.

## Known limits

- Only the Bash tool is watched: a `Read` of `/proc/<pid>/environ`, or a script
  that reads it from inside a file, is not seen.
- The reducer list is a fixed set of shapes; an unusual but correct reduction
  (`perl`, `jq`) is blocked, and the answer is to use one of the listed forms.
- A `cut -d= -f1` placed after a stage that re-joins values (`paste`, `xargs`)
  is trusted as a reduction.
- `xargs -0 -a /proc/<pid>/environ` and other forms that do not contain the
  literal path (a variable holding it) pass unseen.
