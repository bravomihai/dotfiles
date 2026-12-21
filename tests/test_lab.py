"""The VM lab's host side, without starting a guest: CLI, images, ports, archives, cleanup, results."""
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from vm import guest, images, runner  # noqa: E402


def git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True)


class CliTests(unittest.TestCase):
    def test_defaults_run_everything(self):
        args = runner.arguments([])
        self.assertEqual((args.scenario, args.distro, args.debug), (None, None, False))
        self.assertEqual(runner.SCENARIOS, ("install", "sync", "recovery", "desktop", "boot"))
        self.assertEqual(set(runner.DISTROS), {"arch", "debian", "fedora"})

    def test_agreed_forms(self):
        self.assertEqual(runner.arguments(["desktop", "-d", "arch"]).distro, "arch")
        args = runner.arguments(["boot", "--distro", "fedora", "--debug"])
        self.assertEqual((args.scenario, args.distro, args.debug), ("boot", "fedora", True))

    def test_rejected_forms(self):
        for argv in (["--debug"], ["boot", "--debug"], ["shell"], ["-d", "ubuntu"], ["install", "sync"],
                     ["--keep"], ["--dist", "arch"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit), \
                    mock.patch("sys.stderr", io.StringIO()):
                runner.arguments(argv)

    def test_debug_needs_a_terminal(self):
        with mock.patch.object(runner.shutil, "which", return_value="/usr/bin/x"), \
                mock.patch.object(runner.os, "access", return_value=True), \
                mock.patch.object(runner.sys.stdin, "isatty", return_value=False), \
                self.assertRaisesRegex(SystemExit, "terminal"):
            runner.main(["boot", "-d", "arch", "--debug"])

    def test_missing_host_tools_are_named(self):
        with mock.patch.object(runner.shutil, "which", side_effect=lambda exe: None if exe == "cpio" else exe), \
                mock.patch.object(runner.os, "access", return_value=False), \
                self.assertRaisesRegex(SystemExit, r"Missing cpio, access to /dev/kvm"):
            runner.main(["boot"])


class ImageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.payload = b"qcow2 bytes"
        digest = hashlib.sha256(self.payload).hexdigest()
        patches = [mock.patch.object(images, "CACHE", self.cache),
                   mock.patch.dict(images.IMAGES, {"test": ("test.qcow2", "https://example.invalid/t", digest)})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_every_image_is_pinned_over_https(self):
        for distro in runner.DISTROS:
            name, url, digest = images.IMAGES[distro]
            # A dated release, never a moving "latest" that would break the pinned digest.
            self.assertTrue(url.startswith("https://") and url.endswith(".qcow2") and "latest" not in url, url)
            self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_cached_image_is_verified(self):
        (self.cache / "test.qcow2").write_bytes(self.payload)
        with mock.patch.object(images.subprocess, "run") as curl:
            self.assertEqual(images.fetch("test"), self.cache / "test.qcow2")
        curl.assert_not_called()
        (self.cache / "test.qcow2").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            images.fetch("test")

    def test_download_is_published_only_after_verification(self):
        def download(payload):
            def run(cmd, **_):
                Path(cmd[cmd.index("-o") + 1]).write_bytes(payload)
            return run
        with mock.patch.object(images.subprocess, "run", side_effect=download(b"wrong")), \
                self.assertRaises(ValueError):
            images.fetch("test")
        self.assertEqual(list(self.cache.iterdir()), [])
        with mock.patch.object(images.subprocess, "run", side_effect=download(self.payload)) as curl:
            self.assertEqual(images.fetch("test").read_bytes(), self.payload)
        self.assertIn("--proto", curl.call_args.args[0])


class PortTests(unittest.TestCase):
    def test_ssh_forward_from_qemu(self):
        info = ("VLAN -1 (#net050):\n  Protocol[State]    FD  Source Address  Port   Dest. Address  Port RecvQ SendQ\n"
                "  TCP[HOST_FORWARD]  13       127.0.0.1 41993       10.0.2.15    22     0     0\n")
        self.assertEqual(guest.forwarded_port(info), 41993)

    def test_no_forward_is_an_error(self):
        for info in ("", "  TCP[HOST_FORWARD]  13  127.0.0.1 41993  10.0.2.15  2222  0  0\n"):
            with self.subTest(info=info), self.assertRaisesRegex(RuntimeError, "SSH port"):
                guest.forwarded_port(info)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        git(self.repo, "init", "-q")
        (self.repo / ".gitignore").write_text("ignored/\n")
        (self.repo / "tracked").write_text("committed\n")
        git(self.repo, "add", ".")
        git(self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
            "commit", "-qm", "init")
        patch = mock.patch.object(guest, "ROOT", self.repo)
        patch.start()
        self.addCleanup(patch.stop)

    def names(self, data):
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            return {m.name: archive.extractfile(m).read() for m in archive if m.isfile()}

    def test_working_tree_is_frozen_with_uncommitted_and_untracked_files(self):
        (self.repo / "tracked").write_text("edited\n")
        (self.repo / "new").write_text("untracked\n")
        (self.repo / "ignored").mkdir()
        (self.repo / "ignored/secret").write_text("no\n")
        data = runner.sources()
        files = self.names(data)
        self.assertEqual(files["tracked"], b"edited\n")
        self.assertEqual(files["new"], b"untracked\n")
        self.assertNotIn("ignored/secret", files)
        self.assertFalse(any(name.startswith(".git/") for name in files))
        (self.repo / "tracked").write_text("later\n")
        self.assertEqual(self.names(data)["tracked"], b"edited\n")

    def test_deleted_but_tracked_files_are_left_out(self):
        (self.repo / "tracked").unlink()
        self.assertNotIn("tracked", self.names(runner.sources()))


class CleanupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.log = self.dir / "run.log"
        self.addCleanup(guest.STOP.clear)

    def alive(self, pidfile):
        pid = int(pidfile.read_text())
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        # A zombie is gone for our purposes.
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"

    def spawn_tree(self):
        # The child starts its own grandchild, like a boot probe starting QEMU.
        pidfile = self.dir / "grandchild"
        script = f"sleep 60 & echo $! > {pidfile}; wait"
        return ["sh", "-c", script], pidfile

    def wait_for(self, path):
        end = time.monotonic() + 5
        while not (path.exists() and path.read_text().strip()) and time.monotonic() < end:
            time.sleep(0.05)

    def test_timeout_kills_the_whole_process_group(self):
        cmd, pidfile = self.spawn_tree()
        with self.assertRaises(TimeoutError):
            guest.run(cmd, log=self.log, timeout=1)
        self.assertFalse(self.alive(pidfile))

    def test_cancellation_kills_the_whole_process_group(self):
        cmd, pidfile = self.spawn_tree()
        stopper = threading.Thread(target=lambda: (self.wait_for(pidfile), guest.STOP.set()))
        stopper.start()
        with self.assertRaises(InterruptedError):
            guest.run(cmd, log=self.log, timeout=30)
        stopper.join()
        self.assertFalse(self.alive(pidfile))

    def test_failures_and_logging(self):
        with self.assertRaisesRegex(RuntimeError, "exited 3"):
            guest.run(["sh", "-c", "echo out; exit 3"], log=self.log)
        self.assertEqual(guest.run(["sh", "-c", "exit 3"], log=self.log, check=False), 3)
        self.assertIn("$ sh -c 'echo out; exit 3'\nout\n", self.log.read_text())

    def test_scenario_overlay_is_removed_even_on_failure(self):
        disk = self.dir / "scenario.qcow2"
        out = self.dir / "out"
        out.mkdir()
        def overlay(base, dest, log):
            self.assertEqual((base, dest), (self.dir / "baseline.qcow2", disk))
            dest.write_bytes(b"x")
        vm = mock.MagicMock()
        vm.__enter__.return_value = vm
        with mock.patch.object(guest, "overlay", side_effect=overlay), \
                mock.patch.object(guest, "Guest", return_value=vm), \
                mock.patch.object(runner, "exercise", side_effect=RuntimeError("boom")):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                runner.scenario_run(self.dir, self.dir / "baseline.qcow2", out, "install", False)
        self.assertFalse(disk.exists())
        vm.collect.assert_called_once()
        vm.inspect.assert_not_called()

    def test_each_scenario_gets_its_own_snapshot_of_one_baseline(self):
        made = []
        vm = mock.MagicMock()
        vm.__enter__.return_value = vm
        with mock.patch.object(guest, "overlay", side_effect=lambda b, d, l: made.append((b, d))), \
                mock.patch.object(guest, "Guest", return_value=vm), \
                mock.patch.object(runner, "exercise", return_value=("PASS", "")):
            for name in ("install", "sync"):
                out = self.dir / name
                out.mkdir()
                runner.scenario_run(self.dir, self.dir / "baseline.qcow2", out, name, False)
        self.assertEqual(made, [(self.dir / "baseline.qcow2", self.dir / "scenario.qcow2")] * 2)

    def test_cancelled_scenario_skips_collection(self):
        vm = mock.MagicMock()
        vm.__enter__.return_value = vm
        def cancel(*_):
            guest.STOP.set()
            raise InterruptedError("Cancelled")
        out = self.dir / "out"
        out.mkdir()
        with mock.patch.object(guest, "overlay"), mock.patch.object(guest, "Guest", return_value=vm), \
                mock.patch.object(runner, "exercise", side_effect=cancel), self.assertRaises(InterruptedError):
            runner.scenario_run(self.dir, self.dir / "baseline.qcow2", out, "sync", True)
        vm.collect.assert_not_called()
        vm.inspect.assert_not_called()


class ResultTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.results = runner.Results(self.path, ["arch", "debian"], ["install", "boot"])
        self.out = mock.patch("sys.stdout", io.StringIO())
        self.out.start()
        self.addCleanup(self.out.stop)

    def data(self):
        return json.loads((self.path / "result.json").read_text())

    def test_a_tree_without_git_metadata_still_reports(self):
        failed = subprocess.CompletedProcess([], 128, "", "fatal: not a git repository")
        with mock.patch.object(runner.subprocess, "run", return_value=failed):
            self.assertEqual(runner.checkout(), {"commit": None, "dirty": None})

    def test_pass_and_skip_exit_zero(self):
        for distro in ("arch", "debian"):
            for stage, status in (("provision", "PASS"), ("install", "PASS"), ("boot", "SKIP")):
                self.results.update(distro, stage, status, 1.234, "detail")
        self.assertEqual(self.results.summary(), 0)
        data = self.data()
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["results"]["boot"]["debian"], {"status": "SKIP", "seconds": 1.23, "detail": "detail"})
        self.assertEqual(data["commit"] is None, runner.checkout()["commit"] is None)
        if data["commit"] is not None:
            self.assertRegex(data["commit"], r"^[0-9a-f]{40}$")
        self.assertIn("dirty", data)

    def test_failures_and_unfinished_cells_exit_one(self):
        for status in ("FAIL", "WAIT", "RUN"):
            with self.subTest(status=status):
                results = runner.Results(self.path, ["arch"], ["install"])
                results.update("arch", "provision", "PASS")
                results.update("arch", "install", status)
                self.assertEqual(results.summary(), 1)

    def test_failed_provisioning_skips_that_distro_only(self):
        with mock.patch.object(images, "fetch", side_effect=ValueError("Image checksum mismatch")):
            runner.worker("arch", ["install", "boot"], False, self.results, b"")
        rows = self.data()["results"]
        self.assertEqual(rows["provision"]["arch"]["status"], "FAIL")
        self.assertIn("checksum", rows["provision"]["arch"]["detail"])
        self.assertEqual({rows[s]["arch"]["status"] for s in ("install", "boot")}, {"SKIP"})
        self.assertEqual(rows["install"]["debian"]["status"], "WAIT")

    def test_cancelled_run_exits_130(self):
        def worker(distro, scenarios, debug, results, files):
            guest.STOP.set()
        self.addCleanup(guest.STOP.clear)
        with tempfile.TemporaryDirectory() as cache, \
                mock.patch.object(runner.shutil, "which", return_value="/usr/bin/x"), \
                mock.patch.object(runner.os, "access", return_value=True), \
                mock.patch.object(images, "CACHE", Path(cache)), \
                mock.patch.object(runner, "sources", return_value=b""), \
                mock.patch.object(runner, "worker", side_effect=worker), \
                mock.patch.object(runner.signal, "signal"):
            self.assertEqual(runner.main(["install", "-d", "arch"]), 130)
            result = next(Path(cache, "reports").glob("*/result.json"))
            statuses = {c["status"] for row in json.loads(result.read_text())["results"].values() for c in row.values()}
            self.assertEqual(statuses, {"SKIP"})


class GuestOnlyTests(unittest.TestCase):
    def test_probe_refuses_to_run_outside_a_lab_guest(self):
        probe = ROOT / "tests/vm/probe.py"
        with tempfile.TemporaryDirectory() as home:
            p = subprocess.run([sys.executable, "-I", probe, "install", "run"], cwd=home,
                               env={"HOME": home, "PATH": os.environ["PATH"]}, capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("disposable lab guest", p.stderr)

    def test_guest_checks_the_lab_serial_before_use(self):
        vm = guest.Guest(Path("/nonexistent"), None, Path("/nonexistent"))
        calls = []
        with mock.patch.object(vm, "wait"), mock.patch.object(vm, "remote", side_effect=lambda c, **k: calls.append(c)):
            vm.ready()
        self.assertIn("dotfiles-test-lab /sys/class/dmi/id/product_serial", calls[-1])
        self.assertIn("type=1,serial=dotfiles-test-lab", (ROOT / "tests/vm/guest.py").read_text())

    def test_a_hung_handshake_while_rebooting_is_not_a_failure(self):
        vm = guest.Guest(Path("/nonexistent"), None, Path("/nonexistent"))
        replies = iter([TimeoutError("ssh timed out"), 255, 0])
        def remote(command, **kwargs):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply
        with mock.patch.object(vm, "remote", side_effect=remote):
            self.assertEqual([vm.answers("true") for _ in range(3)], [False, False, True])

    def test_guest_commands_never_use_the_host_agent_or_config(self):
        text = (ROOT / "tests/vm/guest.py").read_text()
        for option in ('"-F", "/dev/null"', "IdentityAgent=none", "IdentitiesOnly=yes", "BatchMode=yes",
                       "127.0.0.1:0-:22"):
            self.assertIn(option, text)


class ParallelismTests(unittest.TestCase):
    def test_bounded_by_cpus_and_memory(self):
        def meminfo(mib):
            return f"MemTotal: 1 kB\nMemAvailable: {mib * 1024} kB\n"
        with mock.patch.object(runner.os, "sched_getaffinity", return_value=set(range(32))):
            with mock.patch.object(runner.Path, "read_text", return_value=meminfo(24000)):
                self.assertEqual(runner.parallelism(3), 3)
            with mock.patch.object(runner.Path, "read_text", return_value=meminfo(8000)):
                self.assertEqual(runner.parallelism(3), 1)
            with mock.patch.object(runner.Path, "read_text", return_value=meminfo(1000)):
                self.assertEqual(runner.parallelism(3), 1)
        with mock.patch.object(runner.os, "sched_getaffinity", return_value={0, 1, 2, 3}), \
                mock.patch.object(runner.Path, "read_text", return_value=meminfo(64000)):
            self.assertEqual(runner.parallelism(3), 2)


if __name__ == "__main__":
    unittest.main()
