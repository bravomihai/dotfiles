"""Sync only changes user settings. The report describes everything still requiring action."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import bootstrap
from catalog import Plan, catalog, resolve
import sync_report


class SyncReportTests(unittest.TestCase):
    def test_sync_replays_generated_files_when_packages_are_unavailable(self):
        items = catalog()
        roots = ["nvim", "waybar"]
        def available(package, names):
            return package not in {"pyright", "wireplumber"}
        with patch("catalog.INSTALLABLE", available):
            installed = resolve(items, roots, "generic")
        self.assertNotIn("python", installed.modules["nvim"])
        self.assertNotIn("pyright", installed.packages)
        replay = resolve(items, roots, "generic", lambda key, *_: installed.modules[key])
        self.assertEqual(installed.generated, replay.generated)

    def test_scoped_plan_excludes_other_system_work(self):
        plan = resolve(catalog(), ["bash", "docker", "autosync"], "server", file_scope={"bash"})
        self.assertIn("bash", plan.packages)
        self.assertNotIn("docker", plan.packages)
        self.assertFalse(plan.services or plan.groups or plan.user_services)

    def test_private_seeds_never_invoke_sudo(self):
        plan = Plan("desktop", seed={Path("etc/private-profile"): Path("unused")})
        with patch("apply.os.lstat", side_effect=PermissionError), patch("apply.guard_parents"), \
                patch("apply.subprocess.run") as run:
            self.assertEqual(sync_report.manual_actions(plan, bootstrap.Packages(set(), set(), False)), {})
            run.assert_not_called()

    def test_manual_actions_grouped_even_when_user_files_current(self):
        packages = bootstrap.Packages({"one"}, {"two"}, False)
        plan = Plan("generic", services={"example.service"}, user_services={"example.timer"}, groups={"docker"})
        with patch("sync_report.inactive", side_effect=lambda units, **kw: units), \
                patch("sync_report.missing_groups", return_value={"docker"}), \
                patch("sync_report.system_changes", return_value={Path("/etc/example"): None}):
            report = sync_report.result(plan, Path("/unused"), [], {}, [], False, lambda: packages)
        self.assertEqual(report["status"], "pending")
        self.assertEqual(sync_report.read_pending(json.dumps(report)), {
            "packages": ["one"], "aur": ["two"], "system_files": ["/etc/example"],
            "system_services": ["example.service"], "user_services": ["example.timer"], "groups": ["docker"]})

    def test_failed_verification_never_returns_success(self):
        with tempfile.TemporaryDirectory() as home:
            plan = Plan("generic", generated={Path("missing"): "expected"})
            with self.assertRaisesRegex(ValueError, "missing"):
                sync_report.result(plan, Path(home), [], {}, [], False, self.fail)
            with patch("preferences.changes", return_value={("example", "color"): "dark"}):
                with self.assertRaisesRegex(ValueError, "example.color"):
                    sync_report.verify(Plan("generic"), Path(home))

    def test_noninteractive_conflict_and_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = dict(os.environ, HOME=tmp, XDG_STATE_HOME=tmp + "/state", XDG_CONFIG_HOME=tmp + "/.config",
                       DOTFILES_HOST="no-mapping")
            state = home / "state/dotfiles/selection.json"
            state.parent.mkdir(parents=True)
            saved = dict(version=4, variant="generic", roots=["bash"], options={"bash": []})
            state.write_text(json.dumps(saved))
            local = home / ".bashrc"
            local.write_text("custom")
            cmd = [ROOT / "install.sh", "--sync", "--json"]
            preview = subprocess.run([*cmd, "--dry-run"], env=env, capture_output=True, check=True, timeout=40)
            data = json.loads(preview.stdout)
            self.assertEqual(data["status"], "preview")
            self.assertEqual(data["conflicts"], [".bashrc"])
            with self.assertRaises(ValueError):
                sync_report.read_pending(preview.stdout)
            run = subprocess.run(cmd, input=b"y\n", env=env, capture_output=True, timeout=40)
            self.assertEqual(run.returncode, 1)
            self.assertIn(b"Local changes", run.stderr)
            self.assertEqual(local.read_text(), "custom")
            self.assertEqual(json.loads(state.read_text()), saved)
            self.assertFalse((home / ".bash_profile").exists())

    def test_retired_modes_do_not_dispatch(self):
        for flag in ("--check", "--doctor", "--quick"):
            with self.subTest(flag=flag):
                proc = subprocess.run([ROOT / "install.sh", flag], capture_output=True, input=b"", timeout=15)
                self.assertEqual(proc.returncode, 2)
                self.assertIn(b"unrecognized arguments", proc.stderr)
