#!/usr/bin/env python3
"""self-repair: detect, repair, prove. Throwaway HOME (SR_HOME), zero network, the real ~/.claude is never touched."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "self-repair"
BROKEN = '{"hooks": {"x"\n'


def run(tool, home, recipes=None):
    env = dict(os.environ, SR_HOME=str(home))
    if recipes is not None:
        r = Path(home) / "recipes.json"
        r.write_text(json.dumps(recipes), encoding="utf-8")
        env["SR_RECETTES"] = str(r)
    p = subprocess.run([sys.executable, str(tool), "tour"], env=env, capture_output=True, text=True, timeout=60)
    return p, journal(home)


def journal(home):
    j = Path(home) / ".claude/self-repair/journal.jsonl"
    return [json.loads(x) for x in j.read_text(encoding="utf-8").splitlines()] if j.exists() else []


def fresh(home, bak=True):
    (Path(home) / ".claude").mkdir(parents=True)
    s = Path(home) / ".claude/settings.json"
    s.write_text('{"hooks": {}}\n', encoding="utf-8")
    if bak:
        (Path(home) / ".claude/settings.json.bak").write_text('{"hooks": {}}\n', encoding="utf-8")
    s.write_text(BROKEN, encoding="utf-8")
    return s


def sabotaged(tmp):
    """A copy of the tool with the proof probe unplugged (always rc 0), next to the example recipe."""
    src = TOOL.read_text(encoding="utf-8")
    needle = 'preuve, cause = rc(r["preuve"])'
    assert needle in src
    d = Path(tmp) / "sab"
    d.mkdir()
    (d / "self-repair").write_text(src.replace(needle, 'preuve, cause = 0, ""'), encoding="utf-8")
    (d / "self-repair.recettes.json").write_bytes((ROOT / "tools/self-repair.recettes.json").read_bytes())
    return d / "self-repair"


class SelfRepair(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.home = Path(self._t.name) / "h"

    def test_healthy_writes_nothing(self):
        (self.home / ".claude").mkdir(parents=True)
        (self.home / ".claude/settings.json").write_text("{}", encoding="utf-8")
        p, j = run(TOOL, self.home)
        self.assertEqual((p.returncode, j), (0, []), p.stdout + p.stderr)

    def test_prouve(self):
        s = fresh(self.home)
        p, j = run(TOOL, self.home)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual([x["resultat"] for x in j], ["prouve"])
        self.assertTrue(j[0]["repare"] and j[0]["detecte"])
        json.loads(s.read_text(encoding="utf-8"))

    def test_return_restores_the_broken_bytes(self):
        s = fresh(self.home)
        _, j = run(TOOL, self.home)
        subprocess.run(["bash", "-c", j[0]["retour"]], env=dict(os.environ, SR_HOME=str(self.home)), check=True)
        self.assertEqual(s.read_text(encoding="utf-8"), BROKEN)

    def test_echec_preuve(self):
        fresh(self.home, bak=False)
        p, j = run(TOOL, self.home)
        self.assertEqual(p.returncode, 1)
        self.assertEqual([x["resultat"] for x in j], ["echec-preuve"])

    def test_sans_recette(self):
        (self.home / ".claude/self-repair/alerts").mkdir(parents=True)
        a = self.home / ".claude/self-repair/alerts/unknown-fault.txt"
        a.write_text("x", encoding="utf-8")
        p, j = run(TOOL, self.home, recipes=[])
        self.assertEqual(p.returncode, 1)
        self.assertEqual([(x["panne"], x["resultat"]) for x in j], [("unknown-fault", "sans-recette")])
        self.assertTrue(a.exists())

    def test_cap_two_attempts_a_day(self):
        g = {"nom": "p", "detecteur": "false", "geste": 'echo x >> "$SR_HOME/g.log"', "preuve": "false", "retour": "true"}
        fresh(self.home)
        for _ in range(3):
            p, j = run(TOOL, self.home, recipes=[g])
        self.assertEqual(len((self.home / "g.log").read_text().splitlines()), 2)
        self.assertEqual(len(j), 2)
        self.assertIn("plafond", p.stdout)

    def test_red_control_unplugged_probe_fails_the_prouve_check(self):
        """With the proof probe unplugged, a repair that did not hold is reported "prouve": the echec-preuve
        check (and so the prouve contract) must go red on the sabotaged copy."""
        fresh(self.home, bak=False)
        _, j = run(sabotaged(self._t.name), self.home)
        self.assertEqual([x["resultat"] for x in j], ["prouve"])
        self.assertNotEqual([x["resultat"] for x in j], ["echec-preuve"])  # what test_echec_preuve demands


if __name__ == "__main__":
    unittest.main()
