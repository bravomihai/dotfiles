"""Runs that are interrupted, overlap or meet files that changed after the plan was made."""
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import apply
import initramfs
import main
import restore
from catalog import Plan


def home_env(home):
    return dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=f"{home}/.config", XDG_STATE_HOME=f"{home}/.local/state",
                GSETTINGS_BACKEND="keyfile")


class HomeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.dict(os.environ, home_env(self.home), clear=True))
        self.enterContext(patch.object(apply.progress.current, "say"))
        (self.home / "a").write_text("old a")
        self.plan = Plan("generic", generated={Path("a"): "new a", Path("b"): "new b"})

    def text(self, name):
        path = self.home / name
        return path.read_text() if path.exists() else None

    def restore(self, before=lambda: None):
        run = restore.pick(self.home)
        remove, put_back, conflicts = restore.plan(self.home, run)
        before()
        return restore.apply(self.home, run, remove, put_back), conflicts

    def test_a_killed_run_can_be_restored(self):
        # os._exit stands in for a power cut: no handler gets to clean up.
        with patch.object(Path, "open", autospec=True, side_effect=lambda p, *a, _open=Path.open, **k:
                          os._exit(7) if p == self.home / "b" else _open(p, *a, **k)):
            pid = os.fork()
            if not pid:
                apply.deploy_home(self.plan, self.home)
                os._exit(0)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 7)
        self.assertEqual(self.text("a"), "new a")
        self.assertEqual(self.restore(), ([], []))
        self.assertEqual((self.text("a"), self.text("b")), ("old a", None))

    def test_a_failed_run_leaves_nothing_to_restore(self):
        with patch.object(apply, "changes", side_effect=[[Path("a"), Path("b")], [Path("b")]]), \
                self.assertRaisesRegex(ValueError, "unresolved"):
            apply.deploy_home(self.plan, self.home)
        self.assertEqual((self.text("a"), self.text("b")), ("old a", None))
        self.assertEqual(restore.plan(self.home, restore.pick(self.home)), ([], [], []))

    def test_a_failed_backup_changes_nothing(self):
        with patch.object(apply.shutil, "copy2", side_effect=OSError("disk full")), self.assertRaises(OSError):
            apply.deploy_home(self.plan, self.home)
        self.assertEqual(self.text("a"), "old a")
        self.assertEqual(restore.runs(self.home), [])

    def test_restore_keeps_an_edit_made_while_it_asked(self):
        apply.deploy_home(self.plan, self.home)
        kept, _ = self.restore(before=lambda: (self.home / "a").write_text("edited"))
        self.assertEqual(kept, ["a"])
        self.assertEqual((self.text("a"), self.text("b")), ("edited", None))
        # The rest can follow once the edit is out of the way.
        (self.home / "a").write_text("new a")
        self.assertEqual(self.restore(), ([], []))
        self.assertEqual(self.text("a"), "old a")
        self.assertTrue(json.loads((restore.pick(self.home) / "manifest.json").read_text())["restored"])

    def test_restore_removes_nothing_it_cannot_put_back(self):
        apply.deploy_home(self.plan, self.home)
        (restore.pick(self.home) / "files/a").unlink()
        self.assertIn("no backup copy", self.restore()[1][0])
        self.assertEqual(self.text("a"), "new a")

    def test_an_edit_saved_right_after_the_backup_is_kept(self):
        real = apply.write_manifest

        def edit(*args):
            real(*args)
            (self.home / "a").write_text("edited")
        with patch.object(apply, "write_manifest", edit), self.assertRaisesRegex(ValueError, "changed while"):
            apply.deploy_home(self.plan, self.home)
        self.assertEqual((self.text("a"), self.text("b")), ("edited", None))

    def test_a_relative_link_is_backed_up_and_replaced(self):
        (self.home / "a").rename(self.home / "real")
        (self.home / "a").symlink_to("real")
        apply.deploy_home(self.plan, self.home)
        self.assertFalse((self.home / "a").is_symlink())
        self.assertEqual(self.restore(), ([], []))
        self.assertEqual((self.home / "a").resolve(), self.home / "real")
        self.assertEqual(self.text("real"), "old a")

    def test_a_file_that_appears_while_the_plan_waits_is_kept(self):
        (self.home / ".bashrc").write_text("mine")
        process = subprocess.Popen([ROOT / "install.sh", "--variant", "generic", "bash", "--configs-only"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        seen = ""
        while "[y/N]" not in seen and (char := process.stdout.read(1)):
            seen += char
        (self.home / ".bash_profile").write_text("later")
        output = seen + process.communicate("y\n", timeout=20)[0]
        self.assertEqual(process.returncode, 1, output)
        self.assertIn("Changed since the plan was made", output)
        self.assertEqual((self.text(".bashrc"), self.text(".bash_profile")), ("mine", "later"))

    def test_only_one_run_at_a_time(self):
        with apply.lock(self.home):
            with self.assertRaisesRegex(ValueError, "Another run"):
                apply.lock(self.home)
        apply.lock(self.home).close()


class SystemTests(unittest.TestCase):
    def test_a_lost_executable_bit_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dest = Path(tmp) / "src", Path(tmp).resolve() / "dest"
            for path in (src, dest):
                path.write_text("hook")
            src.chmod(0o755)
            dest.chmod(0o644)
            plan = Plan("desktop", system={dest.relative_to("/"): src})
            self.assertEqual(apply.system_changes(plan), {dest: src})
            dest.chmod(0o755)
            self.assertEqual(apply.system_changes(plan), {})

    def test_a_failed_image_rebuild_is_not_forgotten(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, home_env(tmp), clear=True):
            home = Path(tmp).resolve()
            owed = initramfs.owed(apply.state_dir(home))
            owed.parent.mkdir(parents=True)
            reporter = main.progress.Reporter(None)
            args = (Plan("desktop"), home, main.bootstrap.Packages(set(), set(), False), None, {}, {Path("/etc/x"): None},
                    set(), initramfs.TOOLS[0], set(), set(), reporter)
            with patch("main.deploy_system"), patch("main.run", side_effect=OSError("failed")), self.assertRaises(OSError):
                main.apply_steps(*args)
            self.assertTrue(owed.exists())
            with patch("main.deploy_system"), patch("main.run"):
                main.apply_steps(*args)
            self.assertFalse(owed.exists())

    def test_changed_user_units_are_reloaded_for_the_login_home_only(self):
        plan = Plan("desktop", generated={Path(".config/systemd/user/x.timer"): ""})
        login = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
        for home, state, reloads in ((login, "yes", 1), (login, "no", 0), (Path("/elsewhere"), "yes", 0)):
            with self.subTest(home=home, state=state), patch("apply.shutil.which", return_value="x"), \
                    patch("apply.subprocess.run") as run:
                run.return_value.stdout = f"NeedDaemonReload={state}\n"
                apply.reload_user_units(plan, home)
                self.assertEqual(sum("daemon-reload" in call.args[0] for call in run.call_args_list), reloads)
