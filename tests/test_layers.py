#!/usr/bin/env python3
"""layers.json and the root install.sh, in a throwaway HOME (the real ~/.claude is never touched). Zero network."""
import importlib.machinery
import importlib.util
import contextlib
import fcntl
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "install.sh"
LAYERS = json.loads((ROOT / "layers.json").read_text(encoding="utf-8"))["layers"]
_loader = importlib.machinery.SourceFileLoader("publier_couche", str(ROOT / "tools" / "publier-couche"))
_spec = importlib.util.spec_from_loader("publier_couche", _loader)
PUBLIER = importlib.util.module_from_spec(_spec)
_loader.exec_module(PUBLIER)
# user's own settings, in a shape install.sh would never write (indent 4, no final newline, a hooks block of his)
USER = '{\n    "model": "x",\n    "hooks": {\n        "Stop": [{"matcher": "", "hooks": [{"type": "command", "command": "mine"}]}]\n    }\n}'


def layer(slug):
    return next(x for x in LAYERS if x["slug"] == slug)


def expected(layers, home):
    """(event, matcher, full command) of every unit of these layers, from publier-couche's own table: the
    absolute path of the installed hook and its arguments."""
    hooks = Path(home) / ".claude" / "integrity"
    return {(ev, m, " ".join(["python3", shlex.quote(str(hooks / u / "adapters/claude-code/hooks" / s.split()[0]))]
                              + s.split()[1:]))
            for x in layers for u in x["units"] for ev, m, s in PUBLIER.LAYERS[u]["hooks"]}


def load_install_layers():
    """tools/install-layers as a module, read under the HOME the caller set."""
    loader = importlib.machinery.SourceFileLoader("install_layers", str(ROOT / "tools" / "install-layers"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("install_layers", loader))
    loader.exec_module(mod)
    return mod


class LayerTable(unittest.TestCase):
    def test_numbers_and_slugs(self):
        self.assertEqual([x["number"] for x in LAYERS], list(range(1, 21)))
        self.assertEqual(len({x["slug"] for x in LAYERS}), 20)

    def test_every_unit_in_exactly_one_layer(self):
        listed = subprocess.run([sys.executable, str(ROOT / "tools" / "publier-couche"), "--list"],
                                capture_output=True, text=True, check=True).stdout.split()
        units = [u for x in LAYERS for u in x["units"]]
        self.assertEqual(sorted(units), sorted(listed))  # no unit missing, none unknown, none twice


class RootInstaller(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / ".claude").mkdir()
        self.settings = self.home / ".claude" / "settings.json"
        self.settings.write_text(USER, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_sh(self, *args):
        env = dict(os.environ, HOME=str(self.home), PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(["bash", str(INSTALL), *args], env=env, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=900)  # a unit waiting on its parent's lock: fails, never hangs

    def wired(self):
        hooks = json.loads(self.settings.read_text(encoding="utf-8")).get("hooks", {})
        got = [(ev, g.get("matcher", ""), h["command"])
               for ev, gs in hooks.items() for g in gs for h in g.get("hooks", []) if h["command"] != "mine"]
        self.assertEqual(len(got), len(set(got)))  # nothing wired twice
        for _, _, cmd in got:
            self.assertTrue(os.path.isfile(shlex.split(cmd)[1]), cmd)  # the hook it runs is there
        return set(got)

    def test_one_layer_wires_exactly_its_hooks_and_uninstall_restores_bytes(self):
        r = self.run_sh("shell-truth")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.wired(), expected([layer("shell-truth")], self.home))
        r = self.run_sh("--desinstaller", "2")  # by number
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), USER)
        self.assertEqual(sorted(os.listdir(self.home / ".claude")), ["settings.json"])

    def test_all_wires_the_union_and_uninstall_all_restores_bytes(self):
        r = self.run_sh("--all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.wired(), expected(LAYERS, self.home))
        for x in LAYERS:
            if not x["units"]:
                self.assertIn("layer %d %s: not built yet, skipped" % (x["number"], x["slug"]), r.stdout)
        empty = [x["slug"] for x in LAYERS if not x["units"]]
        self.assertIn("install.sh: %d installed, %d not built yet: %s\n" % (20 - len(empty), len(empty),
                                                                           ", ".join(empty)), r.stdout)
        r = self.run_sh("--desinstaller", "--all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), USER)
        self.assertEqual(sorted(os.listdir(self.home / ".claude")), ["settings.json"])

    def test_restore_is_a_replace_not_an_in_place_write(self):
        self.assertEqual(self.run_sh("shell-truth").returncode, 0)
        before = self.settings.stat().st_ino
        self.assertEqual(self.run_sh("--desinstaller", "shell-truth").returncode, 0)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), USER)
        self.assertNotEqual(self.settings.stat().st_ino, before)  # a new file renamed over it, never truncated
        self.assertEqual(sorted(os.listdir(self.home / ".claude")), ["settings.json"])  # no temp file left

    def test_out_of_order_uninstall_restores_bytes(self):
        for x in ("2", "1"):
            self.assertEqual(self.run_sh(x).returncode, 0)
        self.assertEqual(self.wired(), expected([layer("shell-truth"), layer("destructive-guard")], self.home))
        r = self.run_sh("--desinstaller", "--all")  # layer 2 goes first, though it went in first
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), USER)
        self.assertEqual(sorted(os.listdir(self.home / ".claude")), ["settings.json"])

    def test_settings_symlink_stays_a_link(self):
        target = self.home / "dotfiles" / "claude-settings.json"
        target.parent.mkdir()
        self.settings.rename(target)
        self.settings.symlink_to(target)
        self.assertEqual(self.run_sh("shell-truth").returncode, 0)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(self.wired(), expected([layer("shell-truth")], self.home))  # written on the target
        self.assertEqual(self.run_sh("--desinstaller", "shell-truth").returncode, 0)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), USER)

    def test_empty_layer_is_skipped_cleanly(self):
        # every layer is built now: a copy of the installer reads a layers.json whose layer 16 has no unit
        root = self.home / "root"
        root.mkdir()
        (root / "install.sh").write_bytes(INSTALL.read_bytes())
        (root / "tools").symlink_to(ROOT / "tools")
        table = json.loads((ROOT / "layers.json").read_text(encoding="utf-8"))
        next(x for x in table["layers"] if x["slug"] == "self-repair")["units"] = []
        (root / "layers.json").write_text(json.dumps(table), encoding="utf-8")
        env = dict(os.environ, HOME=str(self.home), PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run(["bash", str(root / "install.sh"), "self-repair"], env=env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=900)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("layer 16 self-repair: not built yet, skipped", r.stdout)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), USER)
        self.assertEqual(sorted(os.listdir(self.home / ".claude")), ["settings.json"])

    def test_failing_unit_leaves_no_half_layer(self):
        # the 4th unit of shell-truth refuses: its destination exists and is not the installer's
        squat = self.home / ".claude" / "integrity" / "gate-home-prefix"
        squat.mkdir(parents=True)
        (squat / "user-file").write_text("his", encoding="utf-8")
        r = self.run_sh("shell-truth")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("FAILED on gate-home-prefix", r.stdout)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), USER)
        self.assertEqual(sorted(os.listdir(self.home / ".claude" / "integrity")), ["gate-home-prefix"])

    def test_unknown_layer_and_list(self):
        self.assertNotEqual(self.run_sh("no-such-layer").returncode, 0)
        out = self.run_sh("--list").stdout
        self.assertEqual(len(out.splitlines()), 20)


class LayerLoop(unittest.TestCase):
    """tools/install-layers with its unit runner replaced: the rollback and the lock, without building anything."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        with mock.patch.dict(os.environ, HOME=self.tmp.name):
            self.mod = load_install_layers()
        self.mod.installed = lambda unit: False
        self.calls = []

    def run_layer(self, fake):
        def run_unit(unit, *opt):
            self.calls.append((unit,) + opt)
            return fake(unit, *opt)
        self.mod.run_unit = run_unit
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                rc = self.mod.main(["shell-truth"])
            except OSError:
                rc = "raised"
        return rc, out.getvalue()

    def test_failed_rollback_is_never_announced_as_done(self):
        rc, out = self.run_layer(lambda unit, *opt: unit == "gate-grep-quantifier" and not opt)
        self.assertEqual(rc, 1)
        self.assertIn(("gate-grep-quantifier", "--desinstaller"), self.calls)
        self.assertNotIn("removed again", out)
        self.assertIn("ROLLBACK FAILED, still installed: gate-grep-quantifier", out)

    def test_exception_mid_layer_still_rolls_back(self):
        def fake(unit, *opt):
            if unit == "gate-set-e-inert" and not opt:
                raise OSError("no space left for the build directory")
            return True
        rc, out = self.run_layer(fake)
        self.assertEqual(rc, "raised")
        self.assertEqual(self.calls[-1], ("gate-grep-quantifier", "--desinstaller"))
        self.assertIn("the units this run added were removed again", out)

    def test_unit_that_wired_then_failed_comes_off_too(self):
        wired = set()  # the registries on disk
        self.mod.installed = lambda unit: unit in wired

        def fake(unit, *opt):
            if opt:
                wired.discard(unit)
                return True
            wired.add(unit)  # wires, then fails on its final write
            return unit != "gate-set-e-inert"
        rc, out = self.run_layer(fake)
        self.assertEqual(rc, 1)
        self.assertEqual(wired, set())
        self.assertIn(("gate-set-e-inert", "--desinstaller"), self.calls)
        self.assertIn("the units this run added were removed again", out)

    def test_home_locked_before_reading_state_and_through_the_layer(self):
        def free():  # True when another open of $HOME can take the lock now
            fd = os.open(self.tmp.name, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False
            finally:
                os.close(fd)
        seen = []
        self.mod.installed = lambda unit: seen.append(free()) or False
        rc, _ = self.run_layer(lambda unit, *opt: not seen.append(free()))
        self.assertEqual(rc, 0)
        self.assertEqual(len(seen), 12)  # 6 state reads, 6 unit runs
        self.assertEqual(set(seen), {False})
        self.assertTrue(free())  # released at the end


if __name__ == "__main__":
    unittest.main()
