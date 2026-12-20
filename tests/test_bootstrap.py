"""No downloads, package manager writes or system changes in these tests."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, call

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import bootstrap
from catalog import catalog, resolve


class BootstrapTests(unittest.TestCase):
    pacman = bootstrap.detect({"ID": "arch"})

    def plan(self, *modules):
        return resolve(catalog(), modules, "laptop")

    def packages(self, plan, installed, index=None):
        return bootstrap.packages(plan, installed, self.pacman, index)

    def test_existing_aur_packages_skip_bootstrap(self):
        request = self.packages(self.plan("brave"), {"brave-bin"})
        self.assertFalse(request.build_yay or request.aur or request.official)

    @patch("bootstrap.shutil.which", return_value=None)
    def test_aur_build_only_when_needed(self, which):
        request = self.packages(self.plan("brave", "1password"), set())
        self.assertTrue(request.build_yay)
        self.assertEqual(request.official, {"git", "base-devel"})
        with patch("bootstrap.run") as run, patch("builtins.input", return_value="y"):
            bootstrap.install(request, self.pacman)
        calls = [c.args for c in run.call_args_list]
        self.assertEqual(calls[0][:4], ("sudo", "pacman", "-Syu", "--needed"))
        self.assertIn(("makepkg", "-si"), calls)
        self.assertEqual(calls[-1], ("yay", "-S", "--needed", "1password", "brave-bin"))
        self.assertEqual(sum("clone" in args for args in calls), 1)
        which.return_value = "/usr/bin/yay"
        self.assertFalse(self.packages(self.plan("brave"), set()).build_yay)

    @patch("bootstrap.run")
    def test_declined_recipe_never_builds(self, run):
        with patch("builtins.input", return_value="n"), self.assertRaises(SystemExit):
            bootstrap.install_yay()
        self.assertTrue(all(c.args[0] == "git" for c in run.call_args_list))

    @patch("bootstrap.subprocess.check_output", return_value="core\nextra\n")
    @patch("bootstrap.subprocess.run")
    def test_openai_only_when_unavailable(self, query, repos):
        plan = self.plan("chatgpt")
        self.assertFalse(self.packages(plan, {"chatgpt-bin"}).setup_chatgpt)
        query.assert_not_called()
        query.return_value.returncode = 0
        self.assertIn("chatgpt-bin", self.packages(plan, set()).official)
        query.return_value.returncode = 1
        request = self.packages(plan, set())
        self.assertTrue(request.setup_chatgpt)
        self.assertNotIn("chatgpt-bin", request.official)
        self.assertIn("curl", request.official)
        repos.return_value = "openai-chatgpt\n"
        with self.assertRaises(ValueError):
            self.packages(plan, set())

    @patch("bootstrap.run")
    def test_openai_confirmation(self, run):
        with patch("builtins.input", return_value="n"), self.assertRaises(SystemExit):
            bootstrap.install_chatgpt()
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[-1], bootstrap.OPENAI)
        with patch("builtins.input", return_value="y"):
            bootstrap.install_chatgpt()
        self.assertEqual(run.call_args_list[-2].args[:2], ("sudo", "bash"))
        self.assertEqual(run.call_args, call("pacman", "-Q", "chatgpt-bin"))

    def test_no_python_readonly_modes_never_call_sudo(self):
        with tempfile.TemporaryDirectory() as tmp:
            for tool in ("bash", "dirname"):
                (Path(tmp)/tool).symlink_to("/usr/bin/" + tool)
            sudo = Path(tmp)/"sudo"
            sudo.write_text("#!/bin/sh\necho unexpected\n")
            sudo.chmod(0o755)
            for flag in ("--sync", "--dry-run", "--check", "--configs-only", "--list", "--help"):
                proc = subprocess.run([ROOT/"install.sh", flag], env=dict(os.environ, PATH=tmp),
                                      capture_output=True, text=True)
                self.assertIn("Python 3.11+", proc.stderr)
                self.assertIn("Install it with:", proc.stderr)
                self.assertNotIn("unexpected", proc.stdout)
