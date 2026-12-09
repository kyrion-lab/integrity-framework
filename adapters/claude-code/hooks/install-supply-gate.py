#!/usr/bin/env python3
"""PreToolUse gate on Bash: supply-chain check before an agent installs something.

WHY: a model sometimes invents a package name, and an attacker can publish a
trapped package under that name; piping a download into a shell runs code nobody
read. Hooks still run when permission prompts are skipped.

What it refuses:
- `curl ... | sh`, `wget -O- ... | bash`, `bash <(curl ...)`: remote code run unread.
- `npm|pnpm|yarn|bun install|add`, `pip|pip3|uv pip install`, `cargo install|add`
  of a package name the registry answers 404 for (invented name).
- With HARNESS_INSTALL_REQUIRE_PIN=1 only: any named package without an exact
  version (`name@1.2.3`, `name==1.2.3`, `cargo ... --version`/`name@1.2.3`).

What it lets through: bare `npm install` (lockfile), local paths, URLs, git
sources, `-r requirements.txt`, any command that names its own registry
(--registry, --index-url), and everything when the registry cannot be reached
(fail-open, journaled `indeterminate`).

Registries (tests point them at a local server): HARNESS_NPM_REGISTRY,
HARNESS_PYPI_REGISTRY, HARNESS_CRATES_REGISTRY.
Escape hatch for the human, in the command: [INSTALL-AUTHORIZED reason=<text>]
Disarm (one session): HARNESS_INSTALL_SUPPLY_GATE_DISABLE=1

Limits, said out loud: see docs/gates/install-supply-gate.md (no typosquat or
package-age check, shell hidden in `bash -c`/`eval`/a script is not seen).
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, "core", "common"))
try:
    from _hook import gate_stat
except Exception:
    sys.exit(0)  # fail-open: a broken helper must never block the work

HOOK = "install-supply"
DISABLE_ENV = "HARNESS_INSTALL_SUPPLY_GATE_DISABLE"
AUTH_RE = re.compile(r"\[INSTALL-AUTHORIZED\s+reason=[^\]]+\]")
MAX_PACKAGES = 8
NPM = os.environ.get("HARNESS_NPM_REGISTRY", "https://registry.npmjs.org").rstrip("/")
PYPI = os.environ.get("HARNESS_PYPI_REGISTRY", "https://pypi.org/pypi").rstrip("/")
CRATES = os.environ.get("HARNESS_CRATES_REGISTRY", "https://crates.io/api/v1/crates").rstrip("/")

START = r"(?:^|[;&|(`]|\$\()\s*(?:\w+=\S+\s+)*(?:sudo\s+)?"
INSTALL = re.compile(START + r"((?:npm|pnpm|yarn|bun)\s+(?:install|i|add)|(?:pip3?|uv\s+pip|python3?\s+-m\s+pip)\s+install"
                     r"|cargo\s+(?:install|add))\b([^;&|`)\n]*)", re.M)
PIPE_SHELL = re.compile(r"\b(?:curl|wget)\b[^;&\n]*\|\s*(?:sudo\s+)?(?:\w*/)?(?:sh|bash|zsh|dash)\b")
PROC_SUBST = re.compile(r"\b(?:sh|bash|zsh|dash)\s+<\(\s*(?:curl|wget)\b")
VALUE_FLAGS = {"-r", "--requirement", "-e", "--editable", "-c", "--constraint", "--registry", "--index-url",
               "-i", "--extra-index-url", "--version", "--vers", "--git", "--path", "--root", "-p", "--package",
               "--tag", "--prefix", "--save-prefix", "--cwd", "--workspace", "-w", "--target", "-t", "--platform",
               "--python", "--python-version", "--index", "-f", "--find-links", "--proxy", "--cache-dir", "--features",
               "-F", "--bin", "--branch", "--rev", "--profile", "--target-dir", "--manifest-path", "--only-binary"}


def clean(cmd):
    """(without comments, without comments and quoted text): a comment or a quoted string is text, not a command."""
    plain, bare, quote, prev = [], [], None, " "
    i = 0
    while i < len(cmd):
        c = cmd[i]
        if quote:
            plain.append(c)
            if c == quote:
                quote = None
            elif c == "\\" and quote == '"' and i + 1 < len(cmd):
                plain.append(cmd[i + 1])
                i += 1
            i += 1
            continue
        if c in "'\"":
            quote = c
            plain.append(c)
            bare.append(c)
        elif c == "#" and (prev.isspace() or prev in ";&|("):
            while i < len(cmd) and cmd[i] != "\n":
                i += 1
            continue
        else:
            plain.append(c)
            bare.append(c)
        prev = c
        i += 1
    return "".join(plain), "".join(bare)


def packages(line):
    """[(kind, name, pinned)] for every named package of every install in the line."""
    out = []
    for m in INSTALL.finditer(line):
        head, rest = m.group(1).split(), m.group(2)
        kind = "npm" if head[0] in ("npm", "pnpm", "yarn", "bun") else "cargo" if head[0] == "cargo" else "pip"
        if re.search(r"--registry|--index-url|--extra-index-url|--git\b|\s-i\s", rest):
            continue  # a registry or source the command names itself: not judged against the public one
        flat = rest.replace('"', "").replace("'", "")
        vm = re.search(r"--vers(?:ion)?(?:=|\s+)(\S+)", flat)
        has_version_flag = bool(vm) and re.fullmatch(r"=?\d+\.\d+\.\d+[\w.+-]*", vm.group(1)) is not None
        words = flat.split()
        if kind == "pip":  # `name @ URL` is a direct reference: a URL, not judged
            direct = re.findall(r"(?:^|\s)(\S+)\s+@\s+\S+", rest.replace('"', "").replace("'", ""))
            words = [w for w in words if w != "@"]
            for d in direct:
                words = [w for w in words if w != d] if d in words else words
            words = [w for w in words if not re.match(r"[\w+.-]+://", w)]
        skip = False
        for word in words:
            if skip:
                skip = False
            elif word in VALUE_FLAGS:
                skip = True
            elif word.startswith(("-", ".", "$", "~")) or re.search(r"[:\\]", word):
                continue
            elif "/" in word and not (kind == "npm" and re.fullmatch(r"@[\w.-]+/[\w.-]+(@\S*)?", word)):
                continue
            elif kind == "npm":
                name = re.sub(r"(?<=.)@.*$", "", word)
                pinned = bool(re.search(r"(?<=.)@\d+\.\d+\.\d+[\w.+-]*$", word))
                out.append((kind, name, pinned))
            elif kind == "cargo":
                name = word.split("@")[0]
                out.append((kind, name, has_version_flag or bool(re.search(r"@=?\d+\.\d+\.\d+[\w.+-]*$", word))))
            else:
                name = re.split(r"[=<>!~\[;]", word)[0]
                out.append((kind, name, re.search(r"===?[\w.!+-]+$", word) is not None and "*" not in word))
    return out


def unknown(kind, name):
    """True only when the registry answers 404. Any other outcome is journaled and lets through."""
    if kind == "npm":
        url = "%s/%s" % (NPM, name.replace("/", "%2f"))
    elif kind == "cargo":
        url = "%s/%s" % (CRATES, name)
    else:
        url = "%s/%s/json" % (PYPI, name)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "integrity-framework-install-supply-gate"})
        urllib.request.urlopen(req, timeout=3).close()
        return False
    except urllib.error.HTTPError as e:
        if e.code != 404:
            gate_stat(HOOK, "indeterminate", package=name, code=e.code)
        return e.code == 404
    except Exception:
        gate_stat(HOOK, "indeterminate", package=name)
        return False


def detect(cmd):
    """(pattern, detail) for the first thing to refuse, else None."""
    cmd, bare = clean(cmd)
    if PIPE_SHELL.search(bare) or PROC_SUBST.search(bare):
        return "download piped into a shell", "remote script run unread"
    found = packages(cmd)
    if len(found) > MAX_PACKAGES:
        gate_stat(HOOK, "partial", packages=len(found), checked=MAX_PACKAGES)
    require_pin = os.environ.get("HARNESS_INSTALL_REQUIRE_PIN") == "1"
    if require_pin:  # no network needed: the limit never applies here
        for kind, name, pinned in found:
            if not pinned:
                return "unpinned package", "%s (%s) has no exact version" % (name, kind)
    for kind, name, pinned in found[:MAX_PACKAGES]:
        if unknown(kind, name):
            return "unknown package", "%s (%s) does not exist in the registry" % (name, kind)
    return None


def main():
    if os.environ.get(DISABLE_ENV) == "1":
        gate_stat(HOOK, "skip-disabled")
        return 0
    try:
        payload = json.load(sys.stdin)
    except Exception:
        gate_stat(HOOK, "fail-open")
        return 0
    if not isinstance(payload, dict) or payload.get("tool_name") != "Bash":
        gate_stat(HOOK, "skip-not-bash")
        return 0
    cmd = (payload.get("tool_input") or {}).get("command") or ""
    hit = detect(cmd)
    if not hit:
        gate_stat(HOOK, "pass")
        return 0
    pattern, detail = hit
    if AUTH_RE.search(cmd):
        gate_stat(HOOK, "skip-authorized", pattern=pattern)
        return 0
    gate_stat(HOOK, "block", pattern=pattern, command=cmd[:120])
    sys.stderr.write(
        "BLOCKED (install-supply gate): %s: %s.\n"
        "WHY: a name the registry does not know is often one a model invented and an attacker can later "
        "publish; a download piped into a shell runs code nobody read.\n"
        "Do this instead: check the exact package name in the registry, pin an exact version "
        "(name@1.2.3, name==1.2.3), or download the script to a file, read it, then run it.\n"
        "If the human operator really wants it, they add the tag [INSTALL-AUTHORIZED reason=...] "
        "to the command. Session kill-switch: %s=1\n" % (pattern, detail, DISABLE_ENV)
    )
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)  # fail-open: a broken gate never blocks the work
