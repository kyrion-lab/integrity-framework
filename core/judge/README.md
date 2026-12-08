# integrity-judge

An agent has its work judged by Codex before it says "done".

A model grading its own work finds what it already believes. `integrity-judge`
hands a file, a commit or a git range to the OpenAI Codex CLI in a read-only,
ephemeral sandbox, with a fixed prompt: list the REAL defects (bugs, false or
missing proof, false greens, departures from the criterion), numbered, and end
with `VERDICT=OK` or `VERDICT=DEFAUTS <n>`. The exit code carries the verdict,
so an agent (or a script) can refuse to call the work finished.

## Prerequisites

- Python 3 and git.
- Codex CLI on `PATH`: `npm install -g @openai/codex` (or `brew install codex`).
- Codex connected to your own account: `codex login`. No API key is read.

## Usage

```
integrity-judge <file | commit | A..B> [--critere "what the work had to do"] [--repo DIR]
```

| rc | meaning |
|---|---|
| 0 | `VERDICT=OK` |
| 1 | `VERDICT=DEFAUTS n` |
| 2 | refused before launch: codex missing, matter empty or over 400 KB |
| 3 | no verdict: codex failed, or no `VERDICT` last line |
| 124 | timeout (`INTEGRITY_JUDGE_TIMEOUT`, 900 s by default) |

The answer goes to stdout. Each run appends one secret-masked line to
`~/.claude/integrity/judge/jobs.jsonl` (`INTEGRITY_JUDGE_DIR` overrides).

For Claude Code, copy `SKILL.md` to `~/.claude/skills/integrity-judge/SKILL.md`
and put `integrity-judge` on `PATH`: the agent judges its commit before it
claims done, and never claims done on an untreated `DEFAUTS`.

Tests: `python3 -m unittest tests/test_judge.py` (a fake codex, no network).

Part of the Integrity Framework by Kyrion (https://kyrion.ca).
