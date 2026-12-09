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
RE_FENCE = re.compile(r"(`{3,}|~{3,}).*?(?:\1|\Z)", re.S)  # an unclosed fence runs to the end
RE_MD_REF = re.compile(r"[\w./~-]+\.md")
RE_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+:")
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
                if val.startswith("[") and val.endswith("]"):
                    val = val[1:-1]
                fm["source"] = [v.strip().strip("\"'") for v in val.split(",") if v.strip()]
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
                data = f.read_bytes()
                h.update(b"%s\0%d\0" % (f.relative_to(p).as_posix().encode(), len(data)) + data)
    else:
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


def resolve(src: str, root: Path) -> Path:
    p = Path(src).expanduser()
    return p if p.is_absolute() else root / p


def looks_like_path(src: str) -> bool:
    """A source is a path unless it is a URL/scheme or free text (has whitespace)."""
    return bool(src) and not RE_SCHEME.match(src) and not re.search(r"\s", src)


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
    for i, src in enumerate(paths):
        p = resolve(src, root)
        if not p.exists():
            continue
        if i >= len(shas):
            why.append("no fingerprint: " + src)
        elif sha(p) != shas[i]:
            why.append("source changed: " + src)
    return why


def lint(mem: Path, root: Path, today: date) -> int:
    notes = load(mem)
    known = {n["slug"] for n in notes} | {n["fm"].get("name", "") for n in notes}
    index_files = [p for p in [mem / "MEMORY.md", *sorted(mem.glob("index-*.md"))] if p.is_file()]
    index_text = "".join(p.read_text(encoding="utf-8", errors="replace") for p in index_files)
    print("memory lint: %s (%d notes)" % (mem, len(notes)))

    index_links = set(RE_LINK.findall(RE_CODE.sub("", RE_FENCE.sub("", index_text))))
    index_refs = {r[2:] if r.startswith("./") else r for r in RE_MD_REF.findall(index_text)}
    dead = [(n["slug"], lk) for n in notes for lk in sorted(n["links"]) if lk not in known]
    dead += [(p.name, lk) for p in index_files
             for lk in sorted(set(RE_LINK.findall(RE_CODE.sub("", RE_FENCE.sub("", p.read_text(encoding="utf-8", errors="replace"))))))
             if lk not in known]
    orphans = [n["slug"] for n in notes
               if n["path"].relative_to(mem).as_posix() not in index_refs and n["slug"] not in index_links]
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
    notes = load(mem)
    rc = 0
    for name in names:
        hits = [n for n in notes if n["path"].resolve() in ((mem / name).resolve(), (mem / (name + ".md")).resolve())]
        if not hits and "/" not in name:
            hits = [n for n in notes if n["slug"] == Path(name).stem]
        if len(hits) != 1:
            print("verify: %s note: %s" % ("ambiguous (give its path)" if hits else "no such", name), file=sys.stderr)
            rc = 2
            continue
        n = hits[0]
        paths = [s for s in n["fm"]["source"] if looks_like_path(s)]
        gone = [s for s in paths if not resolve(s, root).exists()]
        if gone:
            print("verify: %s: source not found: %s (note left unchanged)" % (n["slug"], ", ".join(gone)), file=sys.stderr)
            rc = 1
            continue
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
    """Words of the body only: the frontmatter keys are shared by every note."""
    return set(re.findall(r"[a-z0-9]{4,}", fold(parse(text)[1])))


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
    rest, root, today = [], mem.resolve().parent, date.today()
    args = iter(argv[3:])
    for a in args:
        if a not in ("--root", "--today") and not a.startswith("--"):
            rest.append(a)
            continue
        val = next(args, None)
        if a == "--root" and val:
            root = Path(val)
        elif a == "--today" and parse_day(val):
            today = parse_day(val)
        else:
            print("bad or unknown option: %s %s" % (a, val or ""), file=sys.stderr)
            return 2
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
