"""No downloads, package manager writes or system changes in these tests."""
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


class BootstrapTests(unittest.TestCase):
    pacman = bootstrap.detect({"ID": "arch"})

    def plan(self, *modules):
        return resolve(catalog(), modules, "laptop")

    def packages(self, plan, installed, index=None):
        return bootstrap.packages(plan, installed, self.pacman, index)

    def aur_plan(self, *names):
        return Plan("desktop", extra={("pacman", "aur"): set(names)})

    def test_existing_aur_packages_skip_bootstrap(self):
        request = self.packages(self.aur_plan("example-bin"), {"example-bin"})
        self.assertFalse(request.build_yay or request.aur or request.official)

    @patch("bootstrap.shutil.which", return_value=None)
    def test_aur_build_only_when_needed(self, which):
        request = self.packages(self.aur_plan("example-bin", "example-two"), set())
        self.assertTrue(request.build_yay)
        self.assertEqual(request.official, {"git", "base-devel"})
        with patch("bootstrap.run") as run, patch("bootstrap.subprocess.run") as fetch, \
                patch("builtins.input", return_value="y"):
            bootstrap.install(request, self.pacman)
        calls = [c.args for c in run.call_args_list]
        self.assertEqual(calls[0][:4], ("sudo", "pacman", "-Syu", "--needed"))
        self.assertIn(("makepkg", "-si", "--noconfirm"), calls)
        self.assertEqual(calls[-1][:3], ("yay", "-S", "--needed"))
        self.assertEqual(calls[-1][-2:], ("example-bin", "example-two"))
        self.assertEqual(sum("clone" in c.args[0] for c in fetch.call_args_list), 1)
        which.return_value = "/usr/bin/yay"
        self.assertFalse(self.packages(self.aur_plan("example-bin"), set()).build_yay)

    @patch("bootstrap.subprocess.run")
    @patch("bootstrap.run")
    def test_declined_recipe_never_builds(self, run, fetch):
        with patch("builtins.input", return_value="n"), self.assertRaises(SystemExit):
            bootstrap.build_helper()
        run.assert_not_called()
        self.assertTrue(all(c.args[0][0] == "git" for c in fetch.call_args_list))

    def test_no_python_readonly_modes_never_call_sudo(self):
        with tempfile.TemporaryDirectory() as tmp:
            for tool in ("bash", "dirname"):
                (Path(tmp)/tool).symlink_to("/usr/bin/" + tool)
            sudo = Path(tmp)/"sudo"
            sudo.write_text("#!/bin/sh\necho unexpected\n")
            sudo.chmod(0o755)
            for flag in ("--sync", "--dry-run", "--health", "--configs-only", "--list", "--help"):
                proc = subprocess.run([ROOT/"install.sh", flag], env=dict(os.environ, PATH=tmp),
                                      capture_output=True, text=True)
                self.assertIn("Python 3.11+", proc.stderr)
                self.assertIn("Install it with:", proc.stderr)
                self.assertNotIn("unexpected", proc.stdout)
