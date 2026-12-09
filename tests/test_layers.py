#!/usr/bin/env python3
"""layers.json and the root install.sh, in a throwaway HOME (the real ~/.claude is never touched). Zero network."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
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


def expected(layers):
    """(event, matcher, hook script) of every unit of these layers, from publier-couche's own table."""
    return {(ev, m, s.split()[0]) for x in layers for u in x["units"] for ev, m, s in PUBLIER.LAYERS[u]["hooks"]}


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
                              stdin=subprocess.DEVNULL)

    def wired(self):
        hooks = json.loads(self.settings.read_text(encoding="utf-8")).get("hooks", {})
        got = [(ev, g.get("matcher", ""), os.path.basename(h["command"].split()[1]))
               for ev, gs in hooks.items() for g in gs for h in g.get("hooks", []) if h["command"] != "mine"]
        self.assertEqual(len(got), len(set(got)))  # nothing wired twice
        return set(got)

    def test_one_layer_wires_exactly_its_hooks_and_uninstall_restores_bytes(self):
        r = self.run_sh("shell-truth")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.wired(), expected([layer("shell-truth")]))
        r = self.run_sh("--desinstaller", "2")  # by number
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), USER)
        self.assertEqual(sorted(os.listdir(self.home / ".claude")), ["settings.json"])

    def test_all_wires_the_union_and_uninstall_all_restores_bytes(self):
        r = self.run_sh("--all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.wired(), expected(LAYERS))
        for x in LAYERS:
            if not x["units"]:
                self.assertIn("layer %d %s: not built yet, skipped" % (x["number"], x["slug"]), r.stdout)
        r = self.run_sh("--desinstaller", "--all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), USER)
        self.assertEqual(sorted(os.listdir(self.home / ".claude")), ["settings.json"])

    def test_empty_layer_is_skipped_cleanly(self):
        r = self.run_sh("intent-lock")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("layer 3 intent-lock: not built yet, skipped", r.stdout)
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


if __name__ == "__main__":
    unittest.main()
