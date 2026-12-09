# memory-neighbors-gate

PreToolUse on `Write`. Advisory: it never blocks (exit 0 always). Every
execution logs one line to the gate-stats journal (`advise`,
`pass-no-neighbor`, `skip-existing-note`, `skip-not-memory-note`,
`skip-not-write`, `fail-open`).

## What it does

When the agent writes a NEW `*.md` file inside a directory named `memory`
(not `MEMORY.md`, not `index-*.md`), the hook compares its content with the
existing notes and hands back the three closest, as `additionalContext`:
"if one already says the same thing, enrich it instead of creating a second
one; if one says the opposite, link both and mark the conflict".

What it leaves alone: overwriting an existing note, any other tool, any path
outside a `memory` directory, the index files.

## Why

A memory written note by note drifts into duplicates, and two copies of one
fact is one copy that will go stale unnoticed. The advice has to arrive at
the moment of writing; a rule in a prompt does not.

## Known limits

- Closeness is the share of common words (4+ letters, accents ignored), not
  meaning: a duplicate phrased in other words is not found, and common words
  can pair unrelated notes.
- It advises; whether the agent merges is the agent's call.
- The directory must be named `memory`; a differently named notes folder is
  not covered.
- A payload it cannot parse fails open (the write goes through, silently).

## Test

`tests/test_memory_neighbors_gate.py`: advice on a new note, silence on an
unrelated one, an existing note, an index, another tool, and a broken payload.
