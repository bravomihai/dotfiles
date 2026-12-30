import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import initramfs
from catalog import catalog, resolve

HOOKS = ROOT / "modules/openrgb/initramfs"
UNITS = {Path("etc/systemd/system", name) for name in (
    "openrgb-early.service", "openrgb-late.service", "systemd-hibernate.service.d/60-openrgb.conf")}


class AdapterTests(unittest.TestCase):
    def test_detect_by_binary_in_order(self):
        self.assertIsNone(initramfs.detect(lambda _: None))
        self.assertEqual(initramfs.detect(lambda b: b == "dracut").name, "dracut")
        both = {"dracut", "mkinitcpio"}
        self.assertEqual(initramfs.detect(lambda b: b in both).name, "mkinitcpio")
        self.assertEqual(initramfs.detect(lambda b: b == "update-initramfs").name, "initramfs-tools")

    def test_smbus_driver(self):
        self.assertEqual(initramfs.smbus_driver("vendor_id\t: AuthenticAMD\n"), ("i2c_piix4", "AuthenticAMD"))
        self.assertEqual(initramfs.smbus_driver("vendor_id\t: GenuineIntel\n")[0], "i2c_i801")
        self.assertEqual(initramfs.smbus_driver("model name: Cortex-A76\n"), (None, "unknown"))

    def test_only_detected_tools_files_are_installed(self):
        items = catalog()
        for tool in initramfs.TOOLS:
            with self.subTest(tool.name):
                plan = resolve(items, ["openrgb"], "desktop", machine="x86_64")
                feeding = initramfs.add_files(plan, items, tool, ROOT)
                hooks = set(plan.system) - UNITS
                self.assertTrue(hooks)
                for path in hooks:
                    self.assertTrue((HOOKS / tool.name / path).is_file(), path)
                self.assertEqual(feeding, set(plan.system))
        plan = resolve(items, ["openrgb"], "desktop", machine="x86_64")
        self.assertEqual(initramfs.add_files(plan, items, None, ROOT), UNITS)

    def test_modules_without_flag_feed_nothing(self):
        items = catalog()
        plan = resolve(items, ["paccache"], "generic")
        self.assertEqual(initramfs.add_files(plan, items, initramfs.TOOLS[0], ROOT), set())


class ModeTests(unittest.TestCase):
    def test_executable_sources_install_755(self):
        from unittest.mock import patch
        import apply
        hook = HOOKS / "initramfs-tools/etc/initramfs-tools/hooks/openrgb"
        unit = ROOT / "modules/openrgb/system/etc/systemd/system/openrgb-early.service"
        with patch("apply.run") as run:
            apply.deploy_system({Path("/nonexistent/hook"): hook, Path("/nonexistent/unit"): unit})
        modes = {c.args[-1]: c.args[4] for c in run.call_args_list if c.args[1] == "install"}
        self.assertEqual(modes, {Path("/nonexistent/hook"): "755", Path("/nonexistent/unit"): "644"})


class HookTests(unittest.TestCase):
    def test_shell_syntax(self):
        for path in HOOKS.rglob("*"):
            if path.is_file():
                with self.subTest(str(path.relative_to(HOOKS))):
                    # mkinitcpio and dracut source their files with bash; initramfs-tools runs POSIX sh.
                    shell = "sh" if "initramfs-tools" in path.parts else "bash"
                    proc = subprocess.run([shell, "-n", path], capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_early_rgb_can_be_turned_off(self):
        script = (HOOKS / "initramfs-tools/etc/initramfs-tools/scripts/init-top/openrgb").read_text()
        check = next(line for line in script.splitlines() if "/proc/cmdline" in line).split(" /proc/cmdline")[0]
        for cmdline, on in {"quiet openrgb.early": True, "openrgb.early=1 quiet": True, "openrgb.early=0": False,
                            "openrgb.early=10": False, "xopenrgb.early": False, "quiet": False}.items():
            with self.subTest(cmdline):
                self.assertEqual(subprocess.run(["sh", "-c", check], input=cmdline + "\n", text=True).returncode == 0, on)

    def test_initramfs_tools_scripts_are_executable(self):
        for path in (HOOKS / "initramfs-tools").rglob("*"):
            if path.is_file():
                self.assertTrue(os.access(path, os.X_OK), path)

    def test_no_hardcoded_qt_plugin_path(self):
        for path in HOOKS.rglob("*"):
            if path.is_file():
                self.assertNotIn("BINARIES", path.read_text())
                self.assertIn("libQt", path.read_text()) if "qoffscreen" in path.read_text() else None


if __name__ == "__main__":
    unittest.main()


class EarlyRgbProfileTests(unittest.TestCase):
    PROFILE = Path("etc/openrgb/profiles/early-rgb.json")

    def test_service_and_every_hook_use_early_rgb(self):
        module = Path(__file__).resolve().parents[1] / "modules/openrgb"
        texts = {p: p.read_text() for p in module.rglob("*") if p.is_file() and p.suffix != ".json"}
        self.assertIn("--profile early-rgb", texts[module / "system/etc/systemd/system/openrgb-early.service"])
        for path, text in texts.items():
            if "profiles/" in text:
                self.assertIn("profiles/early-rgb.json", text, path)
                # Fedora's OpenRGB 1.0 release candidate only reads the binary format.
                self.assertIn("/etc/openrgb/early-rgb.orp", text, path)

    def test_late_service_reapplies_the_same_profile_after_boot(self):
        plan = resolve(catalog(), ["openrgb"], "desktop", machine="x86_64")
        self.assertIn("openrgb-late.service", plan.services)
        unit = plan.system[Path("etc/systemd/system/openrgb-late.service")].read_text()
        self.assertIn("--config /etc/openrgb --profile early-rgb\n", unit)
        # --gui would keep it running, and oneshot would delay the login by the whole detection.
        self.assertNotIn("--gui", unit)
        self.assertIn("Type=exec\nRemainAfterExit=yes\n", unit)

    def test_late_service_runs_again_after_hibernation(self):
        plan = resolve(catalog(), ["openrgb"], "desktop", machine="x86_64")
        drop_in = plan.system[Path("etc/systemd/system/systemd-hibernate.service.d/60-openrgb.conf")].read_text()
        # It stays active after the boot run, so only a restart runs it again. The "-" and --no-block
        # keep a failed or slow run from failing or delaying the wake-up.
        self.assertIn("\nExecStartPost=-/usr/bin/systemctl restart --no-block openrgb-late.service\n", drop_in)

    def test_profile_is_seeded_not_managed(self):
        import json
        plan = resolve(catalog(), ["openrgb"], "desktop", machine="x86_64")
        self.assertIn(self.PROFILE, plan.seed)
        self.assertNotIn(self.PROFILE, plan.system)
        data = json.loads(plan.seed[self.PROFILE].read_text())
        self.assertEqual(data, {"profile_name": "early-rgb", "controllers": []})

    def test_seed_does_not_inspect_private_leaf(self):
        import apply
        import diff
        from unittest.mock import patch
        plan = resolve(catalog(), ["openrgb"], "desktop", machine="x86_64")
        dest = Path("/") / self.PROFILE
        original = Path.is_symlink
        def private(path):
            if path == dest:
                raise PermissionError
            return original(path)
        with patch.object(Path, "is_symlink", private), patch.object(apply, "root_exists", return_value=False):
            seeds = apply.missing_seeds(plan)
        with patch.object(Path, "exists", side_effect=PermissionError):
            self.assertEqual(diff.collect(plan, Path.home(), seeds)[0].kind, "system-missing")

    def test_seed_is_created_only_while_missing(self):
        import apply
        from unittest import mock
        plan = resolve(catalog(), ["openrgb"], "desktop", machine="x86_64")
        dest = Path("/") / self.PROFILE
        def lstat(error):
            return mock.patch.object(apply.os, "lstat", side_effect=error)
        with lstat(FileNotFoundError):
            self.assertIn(dest, apply.missing_seeds(plan))
        real = os.lstat("/tmp")
        with lstat(lambda p: real):
            self.assertEqual(apply.missing_seeds(plan), {})
        # A root-only folder: sudo looks; if it can't (no cached password), assume the user's file is there.
        for answer, missing in (("no\n", True), ("yes\n", False), ("", False)):
            with lstat(PermissionError), mock.patch.object(apply.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, answer, "")):
                self.assertEqual(dest in apply.missing_seeds(plan), missing, answer)


class ProfileMigrationTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.unit = Path(tmp.name) / "unit"
        self.unit.write_text("ExecStart=/usr/bin/openrgb --profile legacy-name\n")
        self.target = self.unit.with_name("early-rgb.json")
        self.source = self.unit.with_name("legacy-name.json")

    def test_preserve_private_data_and_never_overwrite(self):
        import json
        import openrgb
        original = '{"profile_name":"legacy-name","controllers":[{"mode":3}],"future":true}'
        self.source.write_text(original)
        openrgb.migrate(self.unit, self.target)
        self.assertEqual(self.source.read_text(), original)
        self.assertEqual(json.loads(self.target.read_text()), dict(json.loads(original), profile_name="early-rgb"))
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        before = self.target.read_bytes()
        self.source.unlink()
        openrgb.migrate(self.unit, self.target)
        self.assertEqual(self.target.read_bytes(), before)

    def test_fail_closed_on_invalid_or_missing_data(self):
        import openrgb
        with self.assertRaises(ValueError):
            openrgb.migrate(self.unit, self.target)
        self.source.write_text("broken")
        with self.assertRaises(ValueError):
            openrgb.migrate(self.unit, self.target)
        self.assertFalse(self.target.exists())
        self.target.write_text('{"profile_name":"early-rgb","controllers":[]}')
        with self.assertRaises(ValueError):
            openrgb.migrate(self.unit, self.target)
        self.unit.write_text("ExecStart=openrgb --profile ../other")
        with self.assertRaises(ValueError):
            openrgb.migrate(self.unit, self.target)

    def test_partial_diff_does_not_replace_boot_files(self):
        import diff
        import openrgb
        from catalog import Plan
        from unittest.mock import patch
        files = {self.unit: self.unit, self.target: self.unit}
        with patch.object(openrgb, "UNIT", self.unit), patch.object(openrgb, "legacy_profile", return_value="old"), \
                patch("diff.deploy_system") as deploy, self.assertRaises(ValueError):
            diff.run(Plan("desktop"), self.unit.parent, files, ask=lambda i, _: "r" if i.rel == self.unit else "s",
                     feeds_image={f.relative_to("/") for f in files}, out=lambda *_: None)
        deploy.assert_not_called()
