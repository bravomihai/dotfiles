"""The hibernate guard against a fake /sys and /proc. Real hibernation is the lab's hibernate scenario."""
import importlib.util
from importlib.machinery import SourceFileLoader
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "modules/hibernate"
sys.path.insert(0, str(ROOT / "installer"))
from catalog import catalog, resolve  # noqa: E402

loader = SourceFileLoader("hibernate_guard", str(MODULE / "system/etc/dotfiles/hibernate"))
sys.dont_write_bytecode = True
guard = importlib.util.module_from_spec(importlib.util.spec_from_loader("hibernate_guard", loader))
loader.exec_module(guard)

HEADER = "Filename Type Size Used Priority\n"
ZRAM = "/dev/zram0 partition 100 0 100\n"
FILE = "/swap/swap\\040file file 100 0 10\n"


class GuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("SYS", "PROC", "MODULES"):
            (self.root / name).mkdir()
            patch = mock.patch.object(guard, name, self.root / name)
            patch.start()
            self.addCleanup(patch.stop)
        (self.root / "MODULES" / guard.os.uname().release).mkdir()
        self.times = "InitRDTimestampMonotonic=1000000\nUserspaceTimestampMonotonic=60000000"
        self.can, self.log = 's "yes"', ""
        patch = mock.patch.object(guard, "output", side_effect=self.output)
        patch.start()
        self.addCleanup(patch.stop)
        self.write("PROC/cmdline", "root=/dev/sda2")
        self.write("PROC/self/mountinfo", "1 0 0:1 /@ / rw - btrfs /dev/dm-0 rw\n2 1 0:2 / /tmp rw - tmpfs tmpfs rw\n")
        self.write("PROC/swaps", HEADER + ZRAM + FILE)
        self.block("sda2")
        self.block("dm-0", "CRYPT-LUKS2-x", "sda2")

    def output(self, *args):
        return {"systemctl": self.times, "busctl": self.can, "journalctl": self.log}[args[0]]

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def block(self, name, uuid=None, *below):
        base = self.root / "SYS/class/block" / name
        base.mkdir(parents=True, exist_ok=True)
        if uuid:
            self.write(f"SYS/class/block/{name}/dm/uuid", uuid + "\n")
        for part in below:
            (base / "slaves" / part).mkdir(parents=True)

    def assertProblem(self, text):
        found = guard.problems()
        self.assertTrue(any(text in p for p in found), found)

    def test_swap_file_on_luks_is_fine(self):
        self.assertEqual(guard.problems(), [])

    def test_zram_alone_does_not_count(self):
        self.write("PROC/swaps", HEADER + ZRAM)
        self.assertProblem("zram doesn't count")

    def test_unencrypted_swap_is_refused(self):
        self.write("PROC/self/mountinfo", "1 0 8:2 / / rw - ext4 /dev/sda2 rw\n")
        self.assertProblem("isn't on LUKS")

    def test_every_swap_counts_not_only_the_first(self):
        self.write("PROC/swaps", HEADER + FILE + "/dev/sda2 partition 100 0 5\n")
        self.assertProblem("/dev/sda2 isn't on LUKS")

    def test_throwaway_key_is_refused(self):
        self.block("dm-1", "CRYPT-PLAIN-swap", "sda2")
        self.write("PROC/swaps", HEADER + "/dev/dm-1 partition 100 0 5\n")
        self.assertProblem("isn't on LUKS")

    def test_volume_is_only_as_private_as_all_its_disks(self):
        self.block("dm-2", "LVM-x", "dm-0")
        self.assertTrue(guard.encrypted("dm-2"))
        self.block("dm-3", "LVM-y", "dm-0", "sda2")
        self.assertFalse(guard.encrypted("dm-3"))

    def test_every_disk_of_a_btrfs_pool_counts(self):
        for name in ("dm-0", "sda2"):
            (self.root / "SYS/fs/btrfs/some-uuid/devices" / name).mkdir(parents=True)
        self.assertProblem("isn't on LUKS")

    def test_nvidia_must_load_after_the_initramfs(self):
        (self.root / "SYS/module/nvidia").mkdir(parents=True)
        self.write("PROC/driver/nvidia/params", 'TemporaryFilePath: "/var/tmp"\n')
        self.log = "[    5.097002] host kernel: nvidia-modeset: Loading NVIDIA UNIX"
        self.assertProblem("loads in the initramfs")
        self.log = "[   61.500000] host kernel: nvidia-modeset: Loading NVIDIA UNIX"
        self.assertEqual(guard.problems(), [])
        self.log = ""
        self.assertProblem("Can't tell")

    def test_nvidia_video_memory_must_land_on_an_encrypted_disk(self):
        self.write("PROC/driver/nvidia/params", 'TemporaryFilePath: "/tmp"\n')
        self.assertProblem("video memory")

    def test_boot_must_be_able_to_load_the_image(self):
        self.times = "InitRDTimestampMonotonic=0\nUserspaceTimestampMonotonic=5"
        self.assertProblem("nothing would load the image")
        self.write("PROC/cmdline", "resume=/dev/dm-0")
        self.assertEqual(guard.problems(), [])

    def test_updated_kernel_and_systemd_refusal(self):
        (self.root / "MODULES" / guard.os.uname().release).rmdir()
        self.assertProblem("Reboot first")
        self.can = 's "na"'
        self.assertProblem("systemd says")
        self.can = 's "no"'
        self.assertProblem("won't let you")

    def test_actions(self):
        with mock.patch.object(guard.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
                mock.patch.object(guard.os, "execv") as execv, mock.patch("sys.stdout", io.StringIO()), \
                mock.patch("sys.stderr", io.StringIO()):
            with mock.patch.object(guard, "problems", return_value=[]):
                self.assertEqual(guard.main(["--check"]), 0)
                run.assert_not_called()
                self.assertEqual(guard.main([]), 0)
                run.assert_called_once_with(["systemctl", "hibernate"])
                guard.main(["--lid"])
                self.assertEqual(execv.call_args.args[1][1], "suspend-then-hibernate")
            run.reset_mock()
            # A lid must always sleep, also when the checks themselves break.
            for broken in (dict(return_value=["no"]), dict(side_effect=OSError("gone"))):
                with mock.patch.object(guard, "problems", **broken):
                    self.assertEqual(guard.main([]), 1)
                    guard.main(["--lid"])
                    self.assertEqual(execv.call_args.args[1][1], "suspend")
            self.assertEqual(guard.main(["--force"]), 2)
            run.assert_not_called()


class ModuleTests(unittest.TestCase):
    def test_opt_in_and_only_the_laptop_changes_the_lid(self):
        items = catalog(ROOT)
        self.assertTrue(items["hibernate"]["opt_in"])
        self.assertNotIn("initramfs", items["hibernate"])
        with mock.patch("catalog.BACKEND", None):
            desktop = resolve(items, ["hibernate"], "desktop")
            laptop = resolve(items, ["hibernate"], "laptop")
        self.assertEqual({str(p) for p in desktop.system}, {"etc/dotfiles/hibernate"})
        self.assertEqual(len(laptop.system), 4)
        self.assertEqual((desktop.reload, laptop.reload), (set(), {"systemd-logind.service"}))


if __name__ == "__main__":
    unittest.main()
