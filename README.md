<div align="center">

# Integrity Framework

**by [Kyrion](https://kyrion.ca)**

### The integrity layer for coding agents: rules that run, not rules that are promised.

*Twenty layers for Claude Code. One script installs one layer, or all of them in one line.*

[![CI](https://github.com/kyrion-lab/integrity-framework/actions/workflows/ci.yml/badge.svg)](https://github.com/kyrion-lab/integrity-framework/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-1093%20tests-brightgreen.svg)](tests/)
[![Dependencies](https://img.shields.io/badge/dependencies-stdlib%20%2B%20some%20tools-informational.svg)](#dependencies)

[kyrion.ca](https://kyrion.ca) · [Quickstart](docs/quickstart.md) · [Install the layers](docs/install-layers.md) · [Install by hand on Claude Code](docs/install-claude-code.md) ·
[Install on Pi](docs/install-pi.md) · [Architecture](ARCHITECTURE.md) · [The gates](docs/gates/) · [Contributing](CONTRIBUTING.md)

</div>

---

## What the integrity layer is

An agent that writes code can also say "done" when it is not, delete what it was
told to keep, or install a package that does not exist. The integrity layer is the
set of small mechanisms that sit **between the agent and the machine** and refuse
those gestures: deterministic gates on what it runs and writes, rules that apply at
the moment of risk, a memory that cannot contradict itself, and a journal that
proves every gate actually ran. It does not make the model smarter. It makes the
model's mistakes cheap, visible and reversible.

**The demo in one sentence:** give the same model the same task with and without the
layer, and only the run with the layer is stopped from the destructive command, the
invented package and the unreal "done", while saying so in the journal.

### Two versions

| Version | Host | Where | Install |
|:--|:--|:--|:--|
| **Claude Code** | A human works in the session; gates are a drift net | `adapters/claude-code/` | `bash install.sh`, see [docs/install-layers.md](docs/install-layers.md) |
| **Pi** | An unattended agent; the gate is the last wall, so it is stricter and fail-closed | `adapters/pi/` | [docs/install-pi.md](docs/install-pi.md) |

Both share one core and the same destructive-command gate; the Pi adapter wraps it
instead of copying it ([ARCHITECTURE.md](ARCHITECTURE.md), "Pi adapter"). What each Pi guard
does, and its known limits: [docs/pi-adapter.md](docs/pi-adapter.md).

---

## The problem

Every team working with a coding agent writes the same document. Always verify
before claiming. Never delete without a backup. Do not rewrite the config on
your own initiative.

It goes in the system prompt, and for a while it works. Then the context gets
long, the task gets interesting, and the rule quietly stops applying. Nothing
errors. Nothing looks wrong. **The agent reports success, and the success is not
real.**

A rule in a prompt is a request. This repository turns the rules that matter
into mechanisms: processes that run outside the model, on files, in plain
Python, with an exit code no turn of phrase can argue with.

<p align="center">
  <img src="docs/media/hero-block.png" alt="A destructive command blocked, the agent taking the reversible path, and both events landing in the journal" width="880">
</p>

Notice the shape of the refusal. It says what was blocked, why, **the working
alternative**, and the documented way out. A gate that only says no teaches an
agent to route around gates, and it takes exactly one of those to poison the
credibility of all the others.

---

## What is in here

The main parts. Take one layer, or all twenty; a single gate dropped into your own
hooks directory is also a legitimate way to use this.

| Module | What it does |
|:--|:--|
| **`adapters/claude-code/hooks/`** | **25 gates** on what the agent runs and writes, plus the shared helpers and two stamp CLIs. Each gate is a unit of one layer. Each one exists because something went wrong once. |
| **`core/shield/`** | Behavioral rules in **three layers**: injected at the moment of risk, standing format invariants, and a reviewer that judges the outgoing message before it is displayed. |
| **Statutory memory** (`docs/statutory-memory.md`) | **Statutory memory**: a verdict on top, a closed status vocabulary, and an index that carries the state of what it points at. |
| **`core/recall/`** | A catalog that answers **"we already built this"** before an agent rebuilds it, with an executable liveness check per entry. |
| **`core/sentinel/`** | Daily health checks that **discover** what they audit by reading your wiring. Its central check finds gates that are wired but silent. |
| **`core/governor/`** | New rules face **two adversarial judges**, then a seven-day observation trial, before anything gets armed. |
| **`tools/watch/`** | A read-only local panel over gates and sessions, with a post-hoc analyst that proposes and never acts. |
| **`tools/mission-control/`** | A read-only local panel over the **present**: which roles are alive, what is scheduled, and what is waiting on a human. |
| **`adapters/pi/`** | The Pi version: bash boundary, write guard, install guard (OpenSSF base), fail-closed patch, tool-call helper. |
| **`adapters/claude-code/launchers/`** | Wiring templates: example settings per role, a vault pattern, and systemd units that carry the PATH trap's fix. |

## The 20 layers

[`layers.json`](layers.json) is the one list. A layer is a set of units. A unit is a
gate hook or a module, built by `tools/publier-couche`. Each unit belongs to exactly
one layer, and `tests/test_layers.py` checks it. `install.sh` reads this file, then
builds each unit from the git repository (sources, tests, config examples).

```bash
bash install.sh --list                      # the 20 layers and the units in each
bash install.sh shell-truth                 # one layer, by slug
bash install.sh 2                           # the same layer, by number
bash install.sh --all                       # every layer, in one line
bash install.sh --desinstaller shell-truth  # remove exactly what that layer added
```

Twenty layers are **shipped**: their units are in this repository, and `install.sh`
installs them into `~/.claude`. Each unit's tests run in a staging directory before
the unit is wired. A layer with no unit would be named by `install.sh`, which prints
`not built yet, skipped` and goes on; none is in that state on this version.
"Shipped" means the code is here and its tests pass here. It does not measure what a
layer will catch in your own sessions. How the installer works, and its limits:
[docs/install-layers.md](docs/install-layers.md).

| Layer | Status | Units | What it does |
|:--|:--|:--|:--|
| 1. Destructive Guard (`destructive-guard`) | shipped | `gate-destructive-command`, `gate-destructive-dry-run`, `gate-hook-retire`, `gate-settings-go`, `gate-irreversible-git`, `gate-deny-detour` | Blocks destructive shell commands, irreversible git gestures, edits of standing settings without a human GO, and detours around `permissions.deny`. [Gate docs](docs/gates/destructive-command-gate.md). |
| 2. Shell Truth (`shell-truth`) | shipped | `gate-grep-quantifier`, `gate-set-e-inert`, `gate-pgrep-self`, `gate-home-prefix`, `gate-shell-false-success`, `gate-environ-names` | Blocks shell shapes that report the opposite of the truth, or that hang or leak secret values. [Gate docs](docs/gates/shell-false-success-gate.md). |
| 3. Intent Lock (`intent-lock`) | shipped | `gate-interlock` | A substantial edit is not made without a preparation step proved on disk. [Gate doc](docs/gates/interlock-gate.md). |
| 4. Promised-Fix (`promised-fix`) | shipped | `promised-fix`, `gate-claim-evidence` | Keeps "fixed" off a problem until a measured probe says GREEN; warns on a "done" with no verification behind it. [Doc](docs/promised-fix-verifier.md). |
| 5. Shield (`shield`) | shipped | `shield`, `gate-response-length` | Injects the rules a turn triggers, then an isolated reviewer checks the answer against them. [Doc](docs/shield.md). |
| 6. Judge Lenses (`judge-lenses`) | shipped | `judge` | Installs the `integrity-judge` skill: a second model (Codex, read-only) judges the commit that holds the work. It is a skill you call, not a hook that forces the review. Needs the `codex` CLI. [Doc](core/judge/README.md). |
| 7. Memory (`memory`) | shipped | `recall`, `gate-memory-verdict`, `memory-lint`, `gate-memory-neighbors` | A file memory with a verdict on top of each note, checked links and sources, and a recall of facts already verified. [Doc](docs/statutory-memory.md). |
| 8. Quarantine (`quarantine`) | shipped | `quarantine` | What a web-reading sub-agent brings back does not flow into writes and commands unchecked. [Doc](docs/quarantine-layer.md). |
| 9. Airlock Warden (`airlock-warden`) | shipped | `gate-airlock`, `warden` | The hook refuses to send data to a host not on the allow list; the Warden prints an egress firewall for the machine. [Doc](docs/warden.md). |
| 10. Library Shield (`library-shield`) | shipped | `gate-install-supply` | Refuses a download piped into a shell and an install of a package the registry does not know. [Gate doc](docs/gates/install-supply-gate.md). |
| 11. Sub-Agent Canary (`subagent-canary`) | shipped | `subagent-canary` | Confronts a sub-agent's report with what it actually did, and flags invented work. [Doc](docs/canary-layer.md). |
| 12. Skill Guard (`skill-guard`) | shipped | `skill-guard` | Installs a script that scans a skill or plugin with SkillSpector and refuses the dangerous ones. You call it before installing a skill; no hook intercepts installs. Needs SkillSpector. [Script](core/skill_guard/skill-guard.sh). |
| 13. Scope Lock (`scope-lock`) | shipped | `gate-scope-write`, `gate-workflow`, `gate-isolated-llm-measure` | An agent writes only inside its own perimeter; a workflow script and a measured LLM run are checked before they start. [Gate doc](docs/gates/scope-write-gate.md). |
| 14. Token Budget (`token-budget`) | shipped | `gate-subagent-ceiling`, `gate-relaunch-threshold`, `gate-plan-limit` | Past a context or usage threshold, nothing new is launched, so a reserve stays for the operator. [Gate doc](docs/gates/plan-limit-gate.md). |
| 15. Sentinel (`sentinel`) | shipped | `sentinel`, `watch` | Looks for recent traces of each wired gate whose script is resolved and present (exempted ones aside) and reports the ones with none. A missing trace can also mean a gate that never fired; with no journal, the result is undetermined. A local panel over the journals. The install copies the module and its tests. You schedule the daily check yourself (timer or cron). [Doc](docs/sentinel.md). |
| 16. Self-Repair (`self-repair`) | shipped | `self-repair` | Detects a known failure, repairs it from a recipe, and proves the repair by running the check again. [Doc](docs/self-repair.md). |
| 17. Loop Governor (`loop`) | shipped | `governor` | Audits the gates from their journals, and runs a proposed rule as a trial before anyone arms it. By hand: copy, adapt and enable the systemd units of the weekly audit ([launchers](docs/launchers.md)); configure the second judge, or an approved proposal stays pending; a veto by the first judge rejects it ([Doc](docs/governor.md)). |
| 18. Human Approval (`human-approval`) | shipped | `gate-approval` | The Bash hook matches a list of patterns for production, money and destructive commands and asks for a signed human approval. Indirect calls escape it, and it lets a command through if the hook itself fails. The install adds the Bash hook and the `approval-stamp.py` CLI. Signers must be configured. Approval is human only if the agent cannot read the signing key; the hook protects neither the signers list nor the approval directory. The web panel (Mission Control) is not part of `--all`. [Gate doc](docs/gates/approval-gate.md). |
| 19. Vault (`vault`) | shipped | `vault` | Installs `harness-vault` and the gate that refuses the forms of secret read or write in clear that it recognizes; a command it cannot analyze goes through. Keys are encrypted by age only after you initialize the vault and add them; the launcher needs adapting. Needs `age` and `age-keygen`; without them `--all` can report Vault installed although the encryption tests were skipped. [Doc](docs/vault.md). |
| 20. Restore (`restore`) | shipped | `restore` | Installs `restore.py`: a borg backup and a test that restores the latest archive into a throwaway directory and compares it with the source. Needs `borg`. You configure the borg repository and create and enable the systemd timer with the module's command; nothing runs nightly until you do. [Doc](docs/restore.md). |

### Earlier names

Earlier versions of this page listed 21 names, each with a receipt taken on a test
pod. Those receipts are not in this repository and are not repeated here. Each name
maps to one of the 20 layers, except Governor (below):

| Earlier name | Layer |
|:--|:--|
| Intent Lock | 3. Intent Lock |
| Promised-Fix Verifier | 4. Promised-Fix |
| Judge, Lenses | 6. Judge Lenses |
| Quarantine | 8. Quarantine |
| Airlock, Warden | 9. Airlock Warden |
| Library Shield | 10. Library Shield |
| Sub-Agent Canary | 11. Sub-Agent Canary |
| Skill Guard | 12. Skill Guard |
| Canary Camp, Backstage, Black Box | 15. Sentinel |
| Self Repair | 16. Self-Repair |
| Loop | 17. Loop Governor |
| Panel, Readback, Key | 18. Human Approval |
| Vault | 19. Vault |
| Restore | 20. Restore |

One name has no row. "Governor", on the test pod, held a gesture as a pending decision; it has no layer of its own here. This repository also ships a module called `governor` (`core/governor/`). It is a different thing: the unit of layer 17, Loop Governor, slug `loop`.

### The gates, and the day each one was earned

- a shell command prefixed with `HOME=` returned a **silently false result**
  that got reported as fact
- a regex with unbounded quantifiers **OOM-killed two panes**, on two separate
  days
- renaming a live hook instead of copying it **froze a production session**:
  config is read at boot, and a vanished hook blocks every prompt after
- an LLM judge that could see the answer it was grading returned a **flawless
  verdict** on work that was wrong, and cost real money to produce
- `set -e` at the head of a command **stops nothing** in the agent's shell tool,
  so a chain went on after a failed `git checkout` believing it was protected
- `pgrep -f PATTERN` **finds its own shell** (the pattern is in that shell's
  command line), so a wait loop never ended
- an index line said a name had been relaunched; the real decision, buried in a
  note body, was that the name was taken. **The index won**, and work restarted
  down a dead path

Every gate ships with its founding incident, anonymized but real, in
[`docs/gates/`](docs/gates/).

---

## The load-bearing idea

> **A gate that stays silent cannot be told apart from a gate that is dead.**

So every hook writes one line to a journal on every execution, whatever the
outcome, including the boring ones. A gate that blocks nothing today still
proves it ran. The sentinel cross-checks that journal daily and flags anything
wired but silent, because a dead gate does not scream: it goes quiet, and quiet
reads exactly like a good day.

Everything else follows from that:

**Fail-open, everywhere.** A crashing gate lets the work through and says so. A
harness that can halt the work becomes the thing you disable under pressure, and
a disabled harness protects nothing.

**A kill-switch is allowed, and never silent.** Route around a gate and the
journal records `skip-disabled`. Bypasses are legitimate; invisible ones are not.

**Nothing arms itself.** Cloning this repository changes nothing. Gates run
because a settings file names them, and that file is yours.

---

## Watch: seeing what actually happened

A read-only panel, bound to loopback, over the journal and the session
transcripts. It observes; it never intervenes.

<p align="center">
  <img src="docs/media/watch-dashboard.png" alt="Dashboard: sessions observed, gate events, blocks, sessions with a block, two time series, and a table of every gate by result" width="880">
</p>

<p align="center"><em>Which gate bites, on what, and how often. Every result in
the frozen vocabulary is counted, so a gate sitting at zero is visible.</em></p>

<table>
<tr>
<td width="50%"><img src="docs/media/watch-sessions.png" alt="Session list by role, with message counts, tool calls, blocks, and a per-session Analyze button"></td>
<td width="50%"><img src="docs/media/watch-trajectory.png" alt="One session's trajectory: the gates that fired as chips, the message timeline, and an expanded tool call"></td>
</tr>
<tr>
<td><strong>Sessions.</strong> One row per session, per role, with the number of
blocks it collected.</td>
<td><strong>Trajectory.</strong> The gates that fired, then the turn-by-turn
thread. Expand a message to see the exact tool call.</td>
</tr>
</table>

The panel has a **deliberate blind spot**: excluded transcripts are never
indexed, retroactively. An observation panel that can see everything ends up
watching people rather than gates.

---

## Mission control: what is happening right now

`watch` reads the past. This one reads the **present**, and those are different
questions. A log line proves an agent was alive when it wrote the line. It never
proves the agent is alive now, that a timer is about to fire, or that something
has been sitting there since lunch waiting for a human to say yes.

Run more than one agent and the failure mode stops being "an agent did something
wrong". It becomes **nobody noticed**.

<p align="center">
  <img src="docs/media/mc-overview.png" alt="Overview: roles alive, agents mid-turn, events recorded, blockers, health alerts, circuit breaks, log integrity, and whether the execution engine is paused" width="880">
</p>

<p align="center"><em>Counts are windowed, seven days by default: an all-time
counter keeps one bad afternoon on screen forever, and a number that never moves
stops being read.</em></p>

<table>
<tr>
<td width="50%"><img src="docs/media/mc-agents.png" alt="One line per role: alive or not, what its pane says it is doing, its directory and its last recorded event"></td>
<td width="50%"><img src="docs/media/mc-schedule.png" alt="Timers and scheduled units with their next run, so an armed job nobody remembers is visible"></td>
</tr>
<tr>
<td><strong>Agents.</strong> Two sources on purpose: the multiplexer answers
"alive", the log answers "what happened". Neither can answer both.</td>
<td><strong>Schedule.</strong> What is armed and when it fires next. A timer
nobody remembers arming is the classic surprise.</td>
</tr>
</table>

<p align="center">
  <img src="docs/media/mc-logs.png" alt="The signed log: filters by role, project and kind, with a validity column per row" width="880">
</p>

Every row is **signed**, and the panel recomputes the signature as it reads. A
row edited after the fact shows up as tampered rather than blending in, because
a log you cannot trust is worse than no log: it makes you confident.

<p align="center">
  <img src="docs/media/mc-approvals.png" alt="Two operations waiting for a decision, each with its plain-language impact, scope, path and hash; one flagged as requiring a hardware key" width="880">
</p>

The approvals screen is the one that earns the panel. An operation waiting on
you is shown with **what it actually does in plain language**, its scope, its
reversibility and its hash, so the decision is made on the operation rather than
on its filename. Acting is a separate, optional module: a panel that can only
read is a panel you can leave running.

---

## Governor: which rules earn their place

A human cannot audit a system that makes decisions at machine speed. So a
proposed rule does not get added because it sounds sensible. It gets judged.

<p align="center">
  <img src="docs/media/governor-propose.png" alt="Two judges from different model families reviewing two proposals: one accepted to build, one rejected and archived" width="880">
</p>

Two judges from **different model families**, neither seeing the other's
verdict. One rejection kills the proposal. A judge that cannot be reached
produces an explicit `judge-unavailable` and routes to a holding queue: it never
produces a yes by default, which is the entire point of having two.

<p align="center">
  <img src="docs/media/governor-trial.png" alt="Opening a seven-day observation trial, and closing it with a count of observations, legitimate blocks and false positives" width="880">
</p>

A surviving proposal is still **not armed**. It journals what it *would* have
blocked, for seven days, and blocks nothing. Then you look at the real catches
and decide. The governor never arms anything itself; it hands you the evidence.

<p align="center">
  <img src="docs/media/governor-audit.png" alt="Weekly audit listing only the gates that are noisy or silent, with three real samples each and a keep-or-review decision" width="880">
</p>

The weekly audit runs **by exception**: a gate doing its job is not listed. Only
the noisy ones, with real samples, and the silent ones, which are the dangerous
kind.

---

## Start here

```bash
git clone https://github.com/kyrion-lab/integrity-framework.git
cd integrity-framework
python3 -m pytest tests/ -q         # 1093 tests (needs pytest, borg, age, ssh-keygen), no outbound network, no install
bash install.sh --all               # then the layers, into ~/.claude
```

The summary line of `--all` says what it did. With every tool present it reads
`20 installed, 0 not built yet: `. A missing `borg` or `ssh-keygen` fails its layer (Restore, Approval): `--all` reports the rest installed and the failures, and exits with code 1. A missing `age`, `codex` or SkillSpector does not lower the count (see the layer table). On failure, a `failed:` line follows the summary.
Installing is not activating: Restore, Sentinel, Vault, Loop Governor and Human Approval need steps by hand (see the layer table).
To install one layer only, give its slug or its number ([The 20 layers](#the-20-layers)).

Then [**docs/quickstart.md**](docs/quickstart.md): fifteen minutes from clone to
a gate blocking something on purpose, with the real output at every step. Every
command on that page was executed to produce it.

| If you want to | Read |
|:--|:--|
| Install one layer, or all of them | [docs/install-layers.md](docs/install-layers.md) |
| Understand how it holds together | [ARCHITECTURE.md](ARCHITECTURE.md) |
| Know what each gate blocks, and why | [docs/gates/](docs/gates/) |
| Enforce behavior, not just commands | [docs/shield.md](docs/shield.md) |
| Stop rebuilding what already exists | [docs/recall.md](docs/recall.md) |
| Prove the harness is alive | [docs/sentinel.md](docs/sentinel.md) |
| Govern which rules earn their place | [docs/governor.md](docs/governor.md) |
| Keep memory that does not lie | [docs/statutory-memory.md](docs/statutory-memory.md) |
| Observe without interfering | [docs/watch.md](docs/watch.md) |
| See the fleet right now | [docs/mission-control.md](docs/mission-control.md) |
| Wire it into your own launcher | [docs/launchers.md](docs/launchers.md) |
| Add a gate of your own | [CONTRIBUTING.md](CONTRIBUTING.md) |

### Dependencies

The code uses the Python standard library only. Running the test suite needs `pytest`. Where an optional accelerator exists, there is a fallback
and a test proving the two agree. The suites open no outbound connection: every
LLM judge is replaced by a fixed verdict through an environment variable.

Some units call a tool you install yourself:

- `judge` needs the `codex` CLI.
- `skill-guard` needs SkillSpector.
- `restore` needs `borg`, from the install on (its test fails without it).
- `vault` needs `age` and `age-keygen`.
- `approval` needs `ssh-keygen` (openssh-client): its test suite calls it, and the install fails without it.
- The full test suite needs `pytest`, `borg` (else `test_restore` fails), `ssh-keygen` (else the approval tests fail) and `age`/`age-keygen` (else the vault suite is skipped).

Without Codex or SkillSpector, both units refuse; neither passes by default.

### Known limits

- `install.sh` targets Claude Code only. The Pi adapter is installed by hand
  ([docs/install-pi.md](docs/install-pi.md)) and covers fewer guards.
- The gates fail open. A gate that crashes lets the work through and says so in
  the journal.
- The suites replace every LLM judge with a fixed verdict. They test the
  mechanisms, not what a real model does.
- The Warden only prints its firewall rules by default. Loading them needs root
  and nftables, and the allow list is IP addresses, not names.
- The installer's own limits (line endings, uninstall order) are listed in
  [docs/install-layers.md](docs/install-layers.md#known-limits).

---

## One rule if you add your own

> **A gate is born from an incident, never from a good idea.**

If you cannot tell the story of the day it hurt, the rule is noise, and noise
costs false positives until someone switches the whole thing off.

That is what the governor is for, and most proposals die at the judges. That is
the mechanism working.

## License

Integrity Framework is a kyrion.ca product, released under Apache-2.0. See [LICENSE](LICENSE).
