"""Quiet runs: progress lines, the log, and what a failure shows."""
import io
import subprocess
from unittest import mock
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import progress
# Assertions use the Unicode set whatever terminal runs the tests.
progress.GLYPHS = progress.glyphs("xterm-256color")


class ParserTests(unittest.TestCase):
    def test_pacman_counts_downloads_then_installs(self):
        step = progress.Step(None, "Packages")
        for line in ["Packages (3)  New Version", " htop-3.5-1-x86_64 downloading...",
                     " tree-2.3-1-x86_64 downloading...", "installing htop...",
                     "Optional dependencies for htop", "upgrading tree..."]:
            progress.parse_pacman(step, line)
        self.assertEqual((step.done, step.total, step.detail), (2, 3, "installing"))

    def test_apt_status_feed(self):
        step = progress.Step(None, "Packages")
        progress.parse_apt(step, "dlstatus:4:17.1177:Retrieving file 4 of 15")
        self.assertEqual((step.detail, round(step.fraction, 2)), ("downloading", 0.17))
        step.count(0, 8)
        progress.parse_apt(step, "Setting up htop ...pmstatus:htop:62.5:Installing htop")
        self.assertEqual((step.detail, step.fraction, step.done), ("installing", 0.625, 5))

    def test_dnf_counter(self):
        step = progress.Step(None, "Packages")
        progress.parse_dnf(step, "[ 12/208] Installing htop-0:3.4-1.x86_64 100% |")
        progress.parse_dnf(step, "Running scriptlet")
        self.assertEqual((step.done, step.total, step.detail), (12, 208, "installing"))

    def test_linux_console_gets_ascii(self):
        console = progress.glyphs("linux")
        self.assertTrue(all(c.isascii() for v in console.values() for c in v))
        self.assertNotEqual(console["full"], console["empty"])
        self.assertEqual(progress.glyphs("xterm-kitty")["full"], "━")

    def test_bar_rendering(self):
        step = progress.Step(None, "Packages")
        self.addCleanup(setattr, progress, "GLYPHS", progress.GLYPHS)
        progress.GLYPHS = progress.glyphs("xterm-256color")
        step.count(5, 10)
        self.assertEqual(step.render(), " 5/10  " + "━" * 10 + "╌" * 10)
        step.count(10)
        self.assertEqual(step.summary(), "10/10")


class ReporterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "logs/install.log"
        self.out = io.StringIO()
        self.reporter = progress.Reporter(log=self.log, stream=self.out)
        self.addCleanup(self.reporter.finish)

    def test_output_goes_to_the_log(self):
        with self.reporter.stage("User files"):
            self.reporter.run(["sh", "-c", "echo noisy; echo more noise >&2"])
        self.reporter.say("Backup: somewhere")
        self.reporter.finish()
        screen = self.out.getvalue()
        self.assertNotIn("noisy", screen)
        self.assertIn("✓ User files", screen)
        self.assertIn("Backup: somewhere", screen)
        self.assertNotIn("Full log", screen)
        self.assertIn("more noise", self.log.read_text())

    def test_failure_shows_the_tail_and_names_the_log(self):
        with self.assertRaises(progress.StepFailed) as caught:
            with self.reporter.stage("Packages"):
                self.reporter.run(["sh", "-c", "seq 1 30; echo 'E: broken packages'; exit 100"])
        screen = self.out.getvalue()
        self.assertIn("✗ Packages", screen)
        self.assertIn("│ E: broken packages", screen)
        self.assertNotIn("│ 10\n", screen)
        self.assertIn("exited 100", str(caught.exception))
        self.assertIn(str(self.log), str(caught.exception))
        self.reporter.finish("boom")
        self.assertIn(f"Full log: {self.log}", self.out.getvalue())

    def test_commands_never_wait_for_input(self):
        with self.reporter.stage("Packages"):
            self.reporter.run(["sh", "-c", "read answer; echo got:$answer"])
        self.reporter.finish()
        self.assertIn("got:", self.log.read_text())

    def test_outside_an_apply_commands_print_as_usual(self):
        reporter = progress.Reporter(stream=self.out, capture=False)
        reporter.say("Backup: x")
        self.assertIn("Backup: x", self.out.getvalue())
        self.assertFalse(self.log.exists())

    def test_every_run_logs_plan_and_points_latest_at_it(self):
        for _ in range(2):
            reporter = progress.configure(self.log.parent.parent, ["Variant: desktop", "Packages: 3"])
            reporter.stream = self.out
            with reporter.stage("Packages"):
                reporter.run(["sh", "-c", "exit 0"])
            reporter.finish()
            latest = (self.log.parent / "latest.log").read_text()
            self.assertIn("Variant: desktop", latest)
            self.assertIn("==> Packages", latest)
            self.assertIn("Result: ok", latest)
            self.assertIn("exit 0", latest)
        self.assertEqual(len(list(self.log.parent.glob("install-*.log"))), 2)
        progress.current = progress.Reporter(capture=False)

    def test_old_logs_are_pruned(self):
        logs = self.log.parent
        logs.mkdir(parents=True)
        for n in range(30):
            (logs / f"install-2026010{n:02d}.log").touch()
        progress.configure(logs.parent).finish()
        self.assertEqual(len(list(logs.glob("install-*.log"))), progress.KEEP_LOGS)
        progress.current = progress.Reporter(capture=False)


if __name__ == "__main__":
    unittest.main()


class QuietConsoleTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.printk = Path(tmp.name)/"printk"
        self.printk.write_text("7\t4\t1\t7\n")

    def run_cmd(self, argv, **kwargs):
        self.calls.append(argv[-1])
        return subprocess.CompletedProcess(argv, 0)

    def test_lowers_and_restores_on_a_text_console(self):
        with mock.patch.object(progress, "on_text_console", return_value=True):
            with self.assertRaises(KeyboardInterrupt):
                with progress.quiet_console(self.printk, self.run_cmd):
                    raise KeyboardInterrupt
        self.assertEqual(self.calls, ["1", "7"])

    def test_leaves_terminals_alone(self):
        with mock.patch.object(progress, "on_text_console", return_value=False):
            with progress.quiet_console(self.printk, self.run_cmd):
                pass
        self.assertEqual(self.calls, [])

    def test_no_restore_when_lowering_failed(self):
        def refuse(argv, **kwargs):
            self.calls.append(argv[-1])
            return subprocess.CompletedProcess(argv, 1)
        with mock.patch.object(progress, "on_text_console", return_value=True):
            with progress.quiet_console(self.printk, refuse):
                pass
        self.assertEqual(self.calls, ["1"])

    def test_console_detection(self):
        with mock.patch.object(progress.os, "ttyname", return_value="/dev/tty2"):
            self.assertTrue(progress.on_text_console())
        with mock.patch.object(progress.os, "ttyname", return_value="/dev/pts/3"):
            self.assertFalse(progress.on_text_console())
        with mock.patch.object(progress.os, "ttyname", side_effect=OSError):
            self.assertFalse(progress.on_text_console())


class HoldKeysTests(unittest.TestCase):
    def test_no_echo_during_steps_and_input_dropped_after(self):
        import os, pty, termios
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        before = termios.tcgetattr(slave)
        with progress.hold_keys(slave):
            flags = termios.tcgetattr(slave)[3]
            self.assertFalse(flags & termios.ECHO)
            self.assertTrue(flags & termios.ISIG)
            os.write(master, b"\n\n")
        self.assertEqual(termios.tcgetattr(slave), before)
        os.set_blocking(slave, False)
        with self.assertRaises(BlockingIOError):
            os.read(slave, 10)

    def test_not_a_terminal(self):
        with tempfile.TemporaryFile() as f, progress.hold_keys(f.fileno()):
            pass

