"""Fixture helpers for the memory tests: build notes and indexes on disk."""


def wr(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def note(name, body="Body.", **fm):
    head = {"name": name, "description": "d " + name, "type": "project", "verified": "2026-05-20", **fm}
    return "---\n" + "".join("%s: %s\n" % kv for kv in head.items()) + "---\n" + body + "\n"


def put(mem, slug, text):
    wr(mem / (slug + ".md"), text)


def index(mem, *slugs):
    wr(mem / "MEMORY.md", "".join("- [%s](%s.md)\n" % (s, s) for s in slugs))
