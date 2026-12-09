#!/usr/bin/env python3
"""memory_lint.py -- a file memory you can trust: lint, verify, neighbors.

A memory directory is a set of one-fact notes (`*.md`, frontmatter) plus a
short index (`MEMORY.md`, optional `index-*.md`). Notes are the source of
truth; the index is pointers. This tool only READS, except `verify`.

Note format (frontmatter, flat `key: value`):
    name: unique-slug            (required)
    description: one line        (required)
    type: user|feedback|project|reference
    source: path[, path]         (where the fact came from; or a YAML list)
    source_sha: sha, sha         (fingerprint of each source, same order)
    verified: YYYY-MM-DD         (last time someone checked the fact)
    stale_after: N               (days; default 90)
Links between notes: [[slug]].

Commands:
    lint <memory-dir> [--root DIR] [--today YYYY-MM-DD]
        dead [[links]], orphans (in no index), missing name/description,
        broken `source:` paths, notes to re-verify (date passed or source
        changed), index larger than 10 KB. rc 1 if a link is dead or a
        source is broken; the rest is reported, never blocking.
    verify <memory-dir> <note>... [--root DIR]
        stamps `verified` = today and recomputes `source_sha`.
    neighbors <memory-dir> <note>
        the 3 notes sharing the most words with <note> (accents ignored).

`--root` is where relative `source:` paths resolve (default: the parent of
the memory directory). Exit codes: 0 clean, 1 findings, 2 usage error.
"""
from __future__ import annotations

import hashlib
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

INDEX_MAX_BYTES = 10_000
DEFAULT_STALE_DAYS = 90
RE_LINK = re.compile(r"\[\[([A-Za-z0-9][A-Za-z0-9_-]*)\]\]")
RE_FENCE = re.compile(r"```.*?```", re.S)
RE_CODE = re.compile(r"`[^`]*`")


def parse(text: str) -> tuple[dict, str]:
    """Return (frontmatter, body). `source` is always a list."""
    fm: dict = {"source": []}
    if not text.startswith("---"):
        return fm, text
    end = text.find("\n---", 3)
    if end == -1:
        return fm, text
    in_list = False
    for line in text[3:end].splitlines():
        item = re.match(r"^\s*-\s*(.+)$", line)
        if in_list and item:
            fm["source"].append(item.group(1).strip().strip("\"'"))
            continue
        in_list = False
        m = re.match(r"^([A-Za-z_]+):\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip().strip("\"'")
        if key == "source":
            if val:
                fm["source"] = [v.strip() for v in val.split(",") if v.strip()]
            else:
                in_list = True
        else:
            fm[key] = val
    return fm, text[end + 4:]


def is_index(p: Path) -> bool:
    return p.name == "MEMORY.md" or p.name.startswith("index-")


def load(mem: Path) -> list[dict]:
    notes = []
    for p in sorted(mem.rglob("*.md")):
        rel = p.relative_to(mem)
        if is_index(p) or any(part.startswith((".", "_")) for part in rel.parts[:-1]):
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        fm, body = parse(text)
        scan = RE_CODE.sub("", RE_FENCE.sub("", body))  # a link inside code is an example
        notes.append({"path": p, "slug": p.stem, "fm": fm, "text": text,
                      "links": set(RE_LINK.findall(scan))})
    return notes


def sha(p: Path) -> str:
    h = hashlib.sha256()
    if p.is_dir():
        for f in sorted(p.rglob("*")):
            if f.is_file():
                h.update(f.relative_to(p).as_posix().encode() + f.read_bytes())
    else:
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


def resolve(src: str, root: Path) -> Path:
    p = Path(src).expanduser()
    return p if p.is_absolute() else root / p


def looks_like_path(src: str) -> bool:
    return "/" in src or src.startswith(("~", ".")) or bool(re.search(r"\.\w{1,5}$", src))


def parse_day(s: str):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def to_reverify(n: dict, root: Path, today: date) -> list[str]:
    """Reasons a note must be re-checked before it is acted on."""
    fm, why = n["fm"], []
    day = parse_day(fm.get("verified", ""))
    ttl = int(fm["stale_after"]) if fm.get("stale_after", "").isdigit() else DEFAULT_STALE_DAYS
    if day is None:
        why.append("no valid `verified` date")
    elif (today - day).days > ttl:
        why.append("verified %d days ago (limit %d)" % ((today - day).days, ttl))
    shas = [s.strip() for s in fm.get("source_sha", "").split(",") if s.strip()]
    paths = [s for s in fm["source"] if looks_like_path(s)]
    for src, old in zip(paths, shas):
        p = resolve(src, root)
        if p.exists() and sha(p) != old:
            why.append("source changed: " + src)
    return why


def lint(mem: Path, root: Path, today: date) -> int:
    notes = load(mem)
    known = {n["slug"] for n in notes} | {n["fm"].get("name", "") for n in notes}
    index_files = [p for p in [mem / "MEMORY.md", *sorted(mem.glob("index-*.md"))] if p.is_file()]
    index_text = "".join(p.read_text(encoding="utf-8", errors="replace") for p in index_files)
    print("memory lint: %s (%d notes)" % (mem, len(notes)))

    dead = [(n["slug"], lk) for n in notes for lk in sorted(n["links"]) if lk not in known]
    orphans = [n["slug"] for n in notes if n["slug"] + ".md" not in index_text]
    thin = [n["slug"] for n in notes if not n["fm"].get("name") or not n["fm"].get("description")]
    broken = [(n["slug"], s) for n in notes for s in n["fm"]["source"]
              if looks_like_path(s) and not resolve(s, root).exists()]
    stale = [(n["slug"], w) for n in notes for w in [to_reverify(n, root, today)] if w]
    big = [p.name for p in index_files if p.stat().st_size > INDEX_MAX_BYTES]

    for title, rows in (("dead links", ["%s -> [[%s]]" % r for r in dead]),
                        ("broken sources", ["%s -> %s" % r for r in broken]),
                        ("orphans (in no index)", orphans),
                        ("missing name/description", thin),
                        ("to re-verify", ["%s (%s)" % (s, "; ".join(w)) for s, w in stale]),
                        ("index over %d bytes" % INDEX_MAX_BYTES, big)):
        print("%s: %d" % (title, len(rows)))
        for r in rows[:40]:
            print("  " + r)
    return 1 if dead or broken else 0


def verify(mem: Path, root: Path, names: list[str]) -> int:
    by = {n["slug"]: n for n in load(mem)}
    rc = 0
    for name in names:
        n = by.get(Path(name).stem)
        if n is None:
            print("verify: no such note: " + name, file=sys.stderr)
            rc = 2
            continue
        paths = [s for s in n["fm"]["source"] if looks_like_path(s) and resolve(s, root).exists()]
        text = set_field(n["text"], "verified", date.today().isoformat())
        if paths:
            text = set_field(text, "source_sha", ", ".join(sha(resolve(s, root)) for s in paths))
        with open(n["path"], "w", encoding="utf-8") as f:
            f.write(text)
        print("verified: " + n["slug"])
    return rc


def set_field(text: str, key: str, val: str) -> str:
    end = text.find("\n---", 3) if text.startswith("---") else -1
    if end == -1:
        return "---\n%s: %s\n---\n%s" % (key, val, text)
    head = text[:end]
    pat = re.compile(r"^%s:.*$" % re.escape(key), re.M)
    head = pat.sub("%s: %s" % (key, val), head, count=1) if pat.search(head) else head + "\n%s: %s" % (key, val)
    return head + text[end:]


def fold(s: str) -> str:
    return unicodedata.normalize("NFD", s.lower()).encode("ascii", "ignore").decode()


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{4,}", fold(text)))


def neighbors_of(text: str, notes: list[dict], skip: Path | None = None, k: int = 3) -> list[tuple[float, str]]:
    mine = words(text)
    scored = []
    for n in notes:
        if skip is not None and n["path"].resolve() == skip.resolve():
            continue
        other = words(n["text"])
        common = len(mine & other)
        if common:
            scored.append((common / len(mine | other), n["path"].name))
    scored.sort(key=lambda s: (-s[0], s[1]))
    return scored[:k]


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] not in ("lint", "verify", "neighbors"):
        print(__doc__, file=sys.stderr)
        return 2
    cmd, mem = argv[1], Path(argv[2])
    rest, root, today = argv[3:], mem.resolve().parent, date.today()
    for flag in ("--root", "--today"):
        if flag in rest:
            i = rest.index(flag)
            val = rest[i + 1] if i + 1 < len(rest) else ""
            del rest[i:i + 2]
            if flag == "--root":
                root = Path(val)
            else:
                today = parse_day(val) or today
    if not mem.is_dir():
        print("memory dir not found: %s" % mem, file=sys.stderr)
        return 2
    if cmd == "lint":
        return lint(mem, root, today)
    if cmd == "verify":
        return verify(mem, root, rest) if rest else 2
    note = mem / rest[0] if rest else None
    if note is None or not note.is_file():
        print("neighbors needs an existing note", file=sys.stderr)
        return 2
    for score, name in neighbors_of(note.read_text(encoding="utf-8", errors="replace"), load(mem), note):
        print("%.3f  %s" % (score, name))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
