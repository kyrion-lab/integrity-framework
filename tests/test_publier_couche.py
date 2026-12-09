#!/usr/bin/env python3
"""install.sh / --desinstaller of the layers made by tools/publier-couche, in a throwaway HOME.

Layers are generated once (A = gate-home-prefix, B = gate-set-e-inert, J = judge, the one with a SKILL.md).
Each test gets its own empty HOME. Zero network, the real ~/.claude is never touched.
This very file serves as "the user's own content": it is not JSON, and it is not a shipped SKILL.md.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "tools" / "publier-couche"
ME = Path(__file__).resolve()
A, B, J, Q = "gate-home-prefix", "gate-set-e-inert", "judge", "quarantine"  # Q: two groups on PreToolUse


def mine(path):
    shutil.copyfile(ME, path)


def is_mine(path):
    return Path(path).read_bytes() == ME.read_bytes()


class PublierCoucheInstall(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gen = tempfile.TemporaryDirectory()
        cls.out = {}
        for slug in (A, B, J, Q):
            d = Path(cls.gen.name) / slug
            r = subprocess.run([sys.executable, str(GEN), slug, str(d)], capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
            cls.out[slug] = d

    @classmethod
    def tearDownClass(cls):
        cls.gen.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.claude = self.home / ".claude"

    def tearDown(self):
        self.tmp.cleanup()

    def sh(self, slug, *args):
        env = dict(os.environ, HOME=str(self.home), PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(["bash", str(self.out[slug] / "install.sh"), *args], capture_output=True, text=True,
                              env=env, stdin=subprocess.DEVNULL, timeout=600)

    def install(self, slug):
        r = self.sh(slug)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def uninstall(self, slug):
        r = self.sh(slug, "--desinstaller")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def left(self):
        return sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*"))

    def test_quarantine_install_wires_injection_scan_in_effective_settings(self):
        self.install(Q)
        s = json.loads((self.claude / "settings.json").read_text(encoding="utf-8"))
        wired = [m["matcher"] for m in s["hooks"].get("PostToolUse", [])
                 for h in m["hooks"] if "injection-scan.py" in h["command"]]
        self.assertEqual(wired, ["WebFetch|WebSearch|mcp__.*"])

    def test_two_layers_installed_then_uninstalled_leave_no_claude(self):
        self.install(A)
        self.install(B)
        self.install(A)  # a reinstall in between changes nothing at the end
        self.uninstall(A)
        self.uninstall(B)
        self.assertEqual(self.left(), [])

    def test_two_groups_on_one_event_leave_no_empty_list(self):
        self.install(Q)  # quarantine wires two PreToolUse groups (different matchers)
        self.uninstall(Q)
        self.assertEqual(self.left(), [])  # before the fix: .claude/settings.json {"hooks": {"PreToolUse": []}}

    def test_two_groups_layer_leaves_the_other_layers_event(self):
        self.install(A)  # A has a PreToolUse group too
        self.install(Q)
        self.uninstall(Q)
        data = json.loads((self.claude / "settings.json").read_text())
        cmds = [h["command"] for g in data["hooks"]["PreToolUse"] for h in g["hooks"]]
        self.assertTrue(cmds and all(A in c for c in cmds), cmds)
        self.uninstall(A)
        self.assertEqual(self.left(), [])

    def test_two_groups_layer_keeps_the_users_own_event(self):
        self.claude.mkdir()
        user = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}]}}
        (self.claude / "settings.json").write_text(json.dumps(user))
        self.install(Q)
        self.uninstall(Q)
        self.assertEqual(json.loads((self.claude / "settings.json").read_text()), user)

    def test_two_groups_layer_keeps_the_users_empty_event(self):
        self.claude.mkdir()
        user = {"hooks": {"PreToolUse": []}}  # empty, but the user's: an event this install did not create stays
        (self.claude / "settings.json").write_text(json.dumps(user))
        self.install(Q)
        self.uninstall(Q)
        self.assertEqual(json.loads((self.claude / "settings.json").read_text()), user)

    def test_event_the_user_emptied_after_install_stays(self):
        self.install(Q)  # virgin HOME: the install creates settings.json and PreToolUse
        settings = self.claude / "settings.json"
        data = json.loads(settings.read_text())
        data["hooks"]["PreToolUse"] = []  # the user empties it himself
        settings.write_text(json.dumps(data))
        self.uninstall(Q)
        self.assertEqual(json.loads(settings.read_text()), {"hooks": {"PreToolUse": []}})

    def test_event_the_user_emptied_then_reinstall_stays(self):
        self.install(Q)
        settings = self.claude / "settings.json"
        data = json.loads(settings.read_text())
        data["hooks"]["PreToolUse"] = []  # the user empties it, then the layer is updated (re-installed)
        settings.write_text(json.dumps(data))
        self.install(Q)
        self.uninstall(Q)
        self.assertEqual(json.loads(settings.read_text()), {"hooks": {"PreToolUse": []}})

    def test_two_layers_event_the_user_emptied_then_one_reinstalled_stays(self):
        self.install(Q)
        self.install(A)  # A wires PreToolUse too: Q created the event
        settings = self.claude / "settings.json"
        data = json.loads(settings.read_text())
        data["hooks"]["PreToolUse"] = []
        settings.write_text(json.dumps(data))
        self.install(A)
        self.uninstall(A)
        self.assertEqual(json.loads(settings.read_text()).get("hooks", {}).get("PreToolUse"), [])

    def test_two_layers_event_the_user_emptied_then_two_groups_layer_reinstalled_stays(self):
        self.install(Q)
        self.install(A)
        settings = self.claude / "settings.json"
        data = json.loads(settings.read_text())
        data["hooks"]["PreToolUse"] = []
        settings.write_text(json.dumps(data))
        self.install(Q)  # two groups: the second must not inherit new_event from A's record
        self.uninstall(Q)
        self.assertEqual(json.loads(settings.read_text()).get("hooks", {}).get("PreToolUse"), [])

    def test_three_layers_event_the_user_emptied_then_a_third_layer_stays(self):
        self.install(Q)
        self.install(A)
        settings = self.claude / "settings.json"
        data = json.loads(settings.read_text())
        data["hooks"]["PreToolUse"] = []
        settings.write_text(json.dumps(data))
        self.install(Q)
        self.install(B)  # installed after: must not take A's old record as proof the event is a layer's
        for slug in (Q, A, B):
            self.uninstall(slug)
        self.assertEqual(json.loads(settings.read_text()).get("hooks", {}).get("PreToolUse"), [])

    def test_event_the_user_deleted_then_recreated_by_a_layer_goes(self):
        self.claude.mkdir()
        settings = self.claude / "settings.json"
        settings.write_text(json.dumps({"hooks": {"PreToolUse": []}}))  # his, at origin
        self.install(A)
        self.install(B)
        data = json.loads(settings.read_text())
        del data["hooks"]["PreToolUse"]  # he takes the whole event out: no longer his
        settings.write_text(json.dumps(data))
        self.install(A)  # re-creates it
        self.uninstall(A)
        self.uninstall(B)
        self.assertNotIn("PreToolUse", json.loads(settings.read_text()).get("hooks", {}))

    def test_origin_from_an_older_installer_is_migrated(self):
        self.install(A)
        origin = self.claude / "integrity" / ".origin.json"
        data = json.loads(origin.read_text())
        del data["events"]  # as an installer from before the "events" key wrote it
        origin.write_text(json.dumps(data))
        self.install(B)
        self.uninstall(A)
        self.uninstall(B)
        self.assertEqual(self.left(), [])

    def test_origin_migration_keeps_an_event_the_user_emptied(self):
        self.install(A)
        settings = self.claude / "settings.json"
        data = json.loads(settings.read_text())
        data["hooks"]["PreToolUse"] = []
        settings.write_text(json.dumps(data))
        self.install(B)  # finds PreToolUse there: its record says so (new_event False)
        origin = self.claude / "integrity" / ".origin.json"
        data = json.loads(origin.read_text())
        del data["events"]
        origin.write_text(json.dumps(data))
        self.install(B)  # the update migrates the origin
        self.uninstall(A)
        self.uninstall(B)
        self.assertEqual(json.loads(settings.read_text()).get("hooks", {}).get("PreToolUse"), [])

    def test_last_uninstall_removes_only_backups_the_installer_made(self):
        self.claude.mkdir()
        keep = self.claude / "settings.json.bak-manuel"
        mine(keep)
        self.install(A)
        self.install(B)  # B backs up the settings.json that A created: an installer backup
        self.assertTrue(any(p.name.startswith("settings.json.bak-" + B) for p in self.claude.iterdir()))
        self.uninstall(A)
        self.uninstall(B)
        self.assertEqual(self.left(), [".claude", ".claude/settings.json.bak-manuel"])
        self.assertTrue(is_mine(keep))

    def test_users_settings_back_as_they_were_with_no_backup_left(self):
        self.claude.mkdir()
        settings = self.claude / "settings.json"
        user = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}}
        settings.write_text(json.dumps(user))
        self.install(A)
        self.install(B)
        self.uninstall(A)
        self.uninstall(B)
        self.assertEqual(self.left(), [".claude", ".claude/settings.json"])
        self.assertEqual(json.loads(settings.read_text()), user)

    def test_backup_kept_when_the_user_changed_his_settings(self):
        self.claude.mkdir()
        settings = self.claude / "settings.json"
        settings.write_text(json.dumps({"model": "x"}))
        self.install(A)
        data = json.loads(settings.read_text())
        data["model"] = "y"  # his own change since install: the pre-install backup is the only copy of "x"
        settings.write_text(json.dumps(data))
        self.uninstall(A)
        baks = [p for p in self.claude.iterdir() if p.name.startswith("settings.json.bak-" + A)]
        self.assertEqual(len(baks), 1)
        self.assertEqual(json.loads(baks[0].read_text()), {"model": "x"})
        self.assertEqual(json.loads(settings.read_text()), {"model": "y"})

    def test_backup_kept_when_true_became_1(self):
        self.claude.mkdir()
        settings = self.claude / "settings.json"
        settings.write_text(json.dumps({"v": True}))
        self.install(A)
        data = json.loads(settings.read_text())
        data["v"] = 1  # equal to True for Python's ==, not the same setting
        settings.write_text(json.dumps(data))
        self.uninstall(A)
        baks = [p for p in self.claude.iterdir() if p.name.startswith("settings.json.bak-")]
        self.assertTrue(any(json.loads(p.read_text()).get("v") is True for p in baks), baks)
        self.assertIs(json.loads(settings.read_text())["v"], 1)  # his 1 stays, never restored to true

    def test_users_file_at_a_backup_path_is_never_removed(self):
        self.claude.mkdir()
        settings = self.claude / "settings.json"
        settings.write_text(json.dumps({"model": "x"}))
        self.install(A)
        bak = next(p for p in self.claude.iterdir() if p.name.startswith("settings.json.bak-"))
        bak.write_text('{"model": "x"}\n')  # the user keeps his own file at that path (same settings, his bytes)
        self.uninstall(A)  # settings.json is back to {"model": "x"}: the installer's own backups would go
        self.assertEqual(bak.read_text() if bak.exists() else None, '{"model": "x"}\n')

    def test_users_file_with_the_backups_very_bytes_is_never_removed(self):
        self.claude.mkdir()
        (self.claude / "settings.json").write_text(json.dumps({"model": "x"}))
        self.install(A)
        bak = next(p for p in self.claude.iterdir() if p.name.startswith("settings.json.bak-"))
        raw = bak.read_bytes()
        bak.unlink()
        bak.write_bytes(raw)  # his own file now, same bytes
        bak.chmod(0o600)
        self.uninstall(A)
        self.assertTrue(bak.exists() and bak.read_bytes() == raw)

    def test_users_link_at_the_backup_path_is_never_removed(self):
        self.claude.mkdir()
        (self.claude / "settings.json").write_text(json.dumps({"model": "x"}))
        self.install(A)
        bak = next(p for p in self.claude.iterdir() if p.name.startswith("settings.json.bak-"))
        moved = self.claude / "mine.json"
        bak.rename(moved)
        bak.symlink_to(moved)  # his link, pointing at the very file the installer wrote
        self.uninstall(A)
        self.assertTrue(bak.is_symlink())

    def test_users_link_at_the_backup_path_never_read_with_a_record_from_before_the_sha(self):
        self.claude.mkdir()
        (self.claude / "settings.json").write_text(json.dumps({"model": "x"}))
        self.install(A)
        record = self.claude / "integrity" / (".%s.installed.json" % A)
        rec = json.loads(record.read_text())
        del rec["backup_sha"]  # as an installer from before 7287854 wrote it
        record.write_text(json.dumps(rec))
        bak = next(p for p in self.claude.iterdir() if p.name.startswith("settings.json.bak-"))
        his = self.claude / "his.json"
        his.write_text('{"model":"x"}')  # his file: same settings, bytes neither json.dumps nor write_json make
        bak.unlink()
        bak.symlink_to(his)
        r = self.sh(A, "--desinstaller")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("restored from", r.stdout)
        self.assertTrue(bak.is_symlink())
        self.assertNotEqual((self.claude / "settings.json").read_text(), his.read_text())

    def test_non_json_file_at_the_backup_path_does_not_break_uninstall(self):
        self.claude.mkdir()
        (self.claude / "settings.json").write_text(json.dumps({"model": "x"}))
        self.install(A)
        bak = next(p for p in self.claude.iterdir() if p.name.startswith("settings.json.bak-"))
        mine(bak)
        self.uninstall(A)
        self.assertTrue(is_mine(bak))
        self.assertEqual(json.loads((self.claude / "settings.json").read_text()), {"model": "x"})

    def test_virgin_home_backup_of_the_users_first_choice_kept(self):
        self.install(A)  # creates settings.json
        settings = self.claude / "settings.json"
        data = json.loads(settings.read_text())
        data["model"] = "x"
        settings.write_text(json.dumps(data))
        self.install(A)  # its backup holds "x"
        data = json.loads(settings.read_text())
        data["model"] = "y"
        settings.write_text(json.dumps(data))
        self.uninstall(A)
        baks = [p for p in self.claude.iterdir() if p.name.startswith("settings.json.bak-")]
        self.assertTrue(any(json.loads(p.read_text()).get("model") == "x" for p in baks), baks)

    def test_backup_kept_when_the_user_took_out_his_empty_event(self):
        self.claude.mkdir()
        settings = self.claude / "settings.json"
        settings.write_text(json.dumps({"hooks": {"Stop": []}}))
        self.install(A)
        data = json.loads(settings.read_text())
        del data["hooks"]["Stop"]
        settings.write_text(json.dumps(data))
        self.uninstall(A)
        baks = [p for p in self.claude.iterdir() if p.name.startswith("settings.json.bak-")]
        self.assertTrue(any("Stop" in json.loads(p.read_text()).get("hooks", {}) for p in baks), baks)

    def test_invalid_settings_refused_before_anything_moves(self):
        self.claude.mkdir()
        settings = self.claude / "settings.json"
        mine(settings)  # a Python file: not valid JSON
        r = self.sh(A)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not valid JSON", r.stderr)
        self.assertEqual(self.left(), [".claude", ".claude/settings.json"])
        self.assertTrue(is_mine(settings))
        shutil.copyfile(ROOT / "adapters" / "claude-code" / "settings.example.json", settings)  # repaired
        self.install(A)
        self.assertTrue((self.claude / "integrity" / A / "MANIFEST").is_file())
        self.uninstall(A)
        self.assertEqual([n for n in self.left() if ".bak-" not in n], [".claude", ".claude/settings.json"])

    def test_reinstall_keeps_a_changed_skill_and_puts_the_new_one_beside_it(self):
        skill = self.claude / "skills" / "integrity-judge" / "SKILL.md"
        new = Path(str(skill) + ".new")
        self.install(J)
        shipped = skill.read_bytes()
        mine(skill)
        r = self.sh(J)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(is_mine(skill))
        self.assertEqual(new.read_bytes(), shipped)
        self.assertIn("SKILL.md.new", r.stdout)
        self.uninstall(J)
        self.assertTrue(is_mine(skill))
        self.assertFalse(new.exists())

    def test_reinstall_replaces_an_unchanged_skill(self):
        skill = self.claude / "skills" / "integrity-judge" / "SKILL.md"
        self.install(J)
        self.install(J)
        self.assertTrue(skill.is_file())
        self.assertFalse(Path(str(skill) + ".new").exists())
        self.uninstall(J)
        self.assertEqual(self.left(), [])


class ShippedTestsAreSelfContained(unittest.TestCase):
    """A layer's test file runs inside the layer's package: it may only name programs that package ships."""

    def test_each_test_file_names_only_its_own_programs(self):
        import importlib.machinery, importlib.util, re
        loader = importlib.machinery.SourceFileLoader("publier_couche_mod", str(GEN))
        spec = importlib.util.spec_from_loader("publier_couche_mod", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        progs = {Path(f).name for d in ("hooks", "warden") for f in (ROOT / "adapters" / "claude-code" / d).glob("*.py")}
        for slug in ("warden", "gate-airlock"):
            layer = mod.LAYERS[slug]
            own = {Path(f).name for f in layer["files"]}
            for t in layer["tests"]:
                named = {n for n in re.findall(r"[\w-]+\.py", (ROOT / t).read_text()) if n in progs}
                self.assertLessEqual(named, own, "%s ships %s, which names %s" % (slug, t, sorted(named - own)))


if __name__ == "__main__":
    unittest.main()
