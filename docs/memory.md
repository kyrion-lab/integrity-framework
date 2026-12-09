# memory -- a file memory you can trust

An agent that keeps notes in files has two ways to go wrong: the notes rot
(a link points nowhere, a source file moved, a fact was true last spring), or
they multiply (the same fact written three times, each a little different).
This module keeps a memory directory honest. It is plain files, no database.

## The format

A memory directory holds one-fact notes (`*.md`) and a short index
(`MEMORY.md`, optionally `index-*.md`). The notes are the source of truth;
the index is pointers.

```
---
name: unique-slug
description: one line
type: user|feedback|project|reference
source: path/to/evidence.md, other/evidence.txt
source_sha: 3fa9c1d20b11, 9be4417a02cc
verified: YYYY-MM-DD
stale_after: 90
---
The fact, in a few lines. Links to other notes look like [[other-slug]].
```

`source:` says where the fact came from (a comma list, or a YAML list).
`source_sha` fingerprints each source in the same order: a note ages when its
source CHANGES, not only when time passes. `verified` is the last day someone
checked the fact; `stale_after` is its shelf life in days (default 90).

Keep the index short (under 10 KB): it is read at every start.

## The tool: `core/memory/memory_lint.py`

```
python3 core/memory/memory_lint.py lint      <memory-dir> [--root DIR] [--today YYYY-MM-DD]
python3 core/memory/memory_lint.py verify    <memory-dir> <note>...
python3 core/memory/memory_lint.py neighbors <memory-dir> <note>
```

`lint` reports dead `[[links]]` (links inside code spans are examples, not
links), notes in no index, notes without name or description, broken
`source:` paths, notes to re-verify (date passed or source changed), and an
oversized index. It exits 1 on a dead link or a broken source (a false
pointer misleads the next session); everything else is reported, never
blocking. `verify` stamps `verified` = today and recomputes `source_sha`:
run it when you re-checked a note and acted on it. `neighbors` prints the
three notes sharing the most words with a given one.

## The hook: memory-neighbors-gate

PreToolUse on `Write`. When the agent creates a NEW note inside a directory
named `memory`, the three closest existing notes arrive in the same turn, so
the agent enriches one instead of writing a duplicate. Advisory only: it never
blocks. See [docs/gates/memory-neighbors-gate.md](gates/memory-neighbors-gate.md).

It pairs with memory-verdict-gate (the verdict
on top of each note) and with [recall](recall.md) (reactivable artifacts, not
facts).

## Known limits

- Proximity is shared words, not meaning: two notes that say the same thing in
  different words are not paired.
- `source_sha` covers files and directories you can read; a URL or a chat
  reference in `source:` is kept but never fingerprinted.
- A `source:` entry with no whitespace and no `scheme:` prefix is read as a
  path, so a bare reference such as `ticket-42` is reported as a broken
  source; write free text with a space, or a URL.
- `verify` refuses a note whose path source is missing (rc 1, note left
  unchanged); fix the `source:` first.
- Fingerprints are the first 12 hex digits of SHA-256: a change is detected,
  not proved absent against an adversary.
- The lint reads the directory you give it; it does not know about notes kept
  elsewhere.
