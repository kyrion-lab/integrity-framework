# install-supply-gate

PreToolUse gate on `Bash`. Exit 2 = block, fail-open everywhere, every execution logs one line to the
gate-stats journal (`pass`, `block`, `skip-disabled`, `skip-not-bash`, `fail-open`,
plus `indeterminate` and `partial` for registry trouble and long package lists).

## What it blocks

- A download piped into a shell: `curl ... | sh`, `wget -qO- ... | sudo bash`, `bash <(curl ...)`.
- `npm|pnpm|yarn|bun install|add`, `pip|pip3|uv pip|python -m pip install`, `cargo install|add` of a package
  name the registry answers **404** for: the name does not exist, often because a model invented it.
- Opt-in only (`HARNESS_INSTALL_REQUIRE_PIN=1`): any named package without an exact version
  (`name@1.2.3`, `name==1.2.3`, `cargo install name --version 1.2.3`).

## What it lets through

- Bare `npm install` (the lockfile decides), local paths, URLs, git sources, `-r requirements.txt`.
- A command that names its own registry (`--registry`, `--index-url`): it is not judged against the public one.
- A download that is not piped into a shell (`curl -o file ...`, `curl ... | jq`).
- Everything when the registry cannot be reached or answers anything but 404 (fail-open, journaled `indeterminate`).

At most 8 package names per command are looked up on the network; more is journaled `partial`. The pinned-version
rule needs no network and is applied to every named package. Strict mode accepts only an exact version: ranges
(`==2.*`, `^1.0`, `>=1`) are refused. A pip direct reference (`name @ URL`) is a URL and passes.

## Configuration

- `HARNESS_NPM_REGISTRY`, `HARNESS_PYPI_REGISTRY`, `HARNESS_CRATES_REGISTRY`: registry base URLs (default: the
  public ones). Tests point them at a local server.
- `HARNESS_INSTALL_REQUIRE_PIN=1`: turns on the pinned-version rule.
- Kill-switch for one session: `HARNESS_INSTALL_SUPPLY_GATE_DISABLE=1`.
- No in-command bypass tag: the command is written by the agent, so a tag in it would prove nothing about
  the human. The kill-switch above, set by the person before launching, is the only way around.

## Why

A model sometimes proposes a package name that does not exist; an attacker publishes a trapped package under
that name and waits. Piping a download into a shell runs code nobody read. Hooks still run when permission
prompts are skipped, so this wall does not depend on the prompt.

## Known limits

- **No typosquat check.** A real package whose name is one letter away from a popular one passes: the registry
  knows it.
- **No age or reputation check.** A package published an hour ago passes. A name that exists but is malicious passes.
- **404 only.** The gate catches the invented name, not the planted one. For the heavier check (malicious-package
  base, version age, look-alike names), see `pi-install-guard`.
- The command is read as a plain shell line: an install hidden in `bash -c '...'`, `eval` or a script file is not seen.
- Pip extras and version specifiers are cut at the first operator; names with unusual syntax may be skipped, not judged.
- **The kill-switch is an environment variable.** An agent that can edit the launcher or the settings that
  set it can disarm the gate; the gate does not defend against that.
- Quoted text and `#` comments are read as text, not commands; code hidden in a quoted string that is
  later executed is not seen.
- The lookup is a live network call (3 s timeout). An offline machine lets everything through.
- Without `HARNESS_INSTALL_REQUIRE_PIN=1`, unpinned installs of existing packages are allowed.

## Test

`tests/test_install_supply_gate.py` (stdlib only, local HTTP server as registry, no outbound network).
