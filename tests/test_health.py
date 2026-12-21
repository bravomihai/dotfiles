"""Health CLI contract and isolated probes, independent of the test host's desktop."""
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
import health
import health_boot
import initramfs
from catalog import Plan


class HealthCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.state = self.home / "state/dotfiles/selection.json"
        self.env = dict(os.environ, HOME=tmp.name, XDG_STATE_HOME=tmp.name + "/state",
                        XDG_CONFIG_HOME=tmp.name + "/.config",
                        GSETTINGS_BACKEND="keyfile")
        self.env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
        # A diagnostic must not prompt, contact a remote or start a service.
        for exe in ("sudo", "systemctl", "git"):
            path = self.home / exe
            path.write_text('#!/bin/sh\necho "$@" >> "$HOME/commands"\nexit 1\n')
            path.chmod(0o755)
        self.env["PATH"] = tmp.name + ":" + self.env["PATH"]

    def cli(self, *args):
        return subprocess.run([ROOT / "install.sh", *args], env=self.env, cwd=self.home, text=True,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=40, start_new_session=True)

    def report(self, *args):
        proc = self.cli("--health", "--json", *args)
        self.assertIn(proc.returncode, (0, 1), proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(proc.returncode, int(result["counts"]["fail"] > 0))
        self.assertEqual(sum(result["counts"].values()), len(result["checks"]))
        commands = self.home / "commands"
        if commands.exists():
            for line in commands.read_text().splitlines():
                self.assertTrue("list-units" in line or line == f"-C {ROOT} rev-parse HEAD", line)
        return result["scope"], {c["id"]: c for c in result["checks"]}

    def test_autosync_checks_timer_without_keys_unless_disabled(self):
        _, checks = self.report("autosync", "--variant", "server")
        self.assertEqual(checks["automation.signers"]["status"], "warn")
        self.assertIn('* namespaces="git" ssh-ed25519', checks["automation.signers"]["fix"])
        self.assertEqual(checks["services.user"]["status"], "skip")  # Unreachable user bus.
        config = self.home / ".config/dotfiles/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("[autosync]\nenabled = false\n")
        _, checks = self.report("autosync", "--variant", "server")
        self.assertEqual(checks["automation.enabled"]["status"], "skip")
        self.assertNotIn("automation.signers", checks)
        self.assertNotIn("services.user", checks)

    def test_unconfigured_no_install(self):
        scope, checks = self.report()
        self.assertFalse(scope)
        self.assertEqual(checks["system.scope"]["status"], "skip")
        self.assertFalse(self.state.parent.exists())

    def test_profile_defaults_and_module_scope(self):
        scope, checks = self.report("--profile", "dutchman")
        self.assertEqual(scope["variant"], "server")
        self.assertNotIn("desktop.session", checks)
        self.assertEqual(checks["configuration.links"]["status"], "fail")
        scope, checks = self.report("git", "--variant", "desktop")
        self.assertEqual(scope["modules"], ["git"])
        self.assertNotIn("services.system", checks)
        self.assertFalse(self.state.exists())
        self.assertIn("Configuration", self.cli("--health", "git", "--variant", "desktop").stdout)

    def test_stale_selection_and_broken_link_preserved(self):
        self.state.parent.mkdir(parents=True)
        old = json.dumps(dict(version=4, profile="desktop", variant="desktop",
                              roots=["bash", "retired"], options={"bash": [], "retired": []}))
        self.state.write_text(old)
        link = self.home / ".bashrc"
        link.symlink_to("missing")
        scope, checks = self.report()
        self.assertEqual(scope["profile"], "blackpearl")
        # Deleted modules are not reported by name anywhere.
        self.assertNotIn("system.retired", checks)
        self.assertFalse(any("retired" in c["message"] for c in checks.values()))
        self.assertEqual(checks["configuration.links"]["status"], "fail")
        self.assertTrue(checks["configuration.links"]["fix"])
        self.assertEqual(os.readlink(link), "missing")
        self.assertEqual(self.state.read_text(), old)

    def test_corrupt_state_still_emits_json(self):
        self.state.parent.mkdir(parents=True)
        self.state.write_text("{")
        _, checks = self.report()
        self.assertEqual(checks["system.selection"]["status"], "fail")
        self.assertEqual(self.state.read_text(), "{")

    def test_conflicting_modes(self):
        for args in [("--json",), ("--health", "--sync"), ("--health", "-i"),
                     ("--health", "--profile", "silentmary", "git"), ("--health", "--sync"),
                     ("--health", "unknown")]:
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args).returncode, 2)


class Probes(unittest.TestCase):
    def test_boot_evidence(self):
        first = "Inserted module 'i2c_i801'\n"
        second = "Inserted module 'i2c_dev'\n"
        start = "Started Apply the OpenRGB profile in the initramfs.\n"
        for log, status in [(first + second + start, "ok"), (start + first + second, "fail"),
                            (first + start, "skip"), (first + second, "skip")]:
            r = health.Report()
            health_boot.journal(r, log + "Profile loaded successfully", "i2c_i801")
            self.assertEqual(r.checks[0]["status"], status)
            self.assertEqual(r.checks[1]["status"], "ok")

    def test_private_and_incomplete_image(self):
        r = health.Report()
        tool = initramfs.TOOLS[0]
        with patch("health_boot.image_path", side_effect=PermissionError):
            health_boot.image(r, tool, "i2c_i801", self.fail)
        self.assertEqual(r.checks[-1]["status"], "skip")
        with patch("health_boot.image_path", return_value=Path(__file__)):
            health_boot.image(r, tool, "i2c_i801", lambda *a, **kw: "usr/bin/openrgb")
        self.assertEqual(r.checks[-1]["status"], "warn")
        self.assertIn("i2c_dev", r.checks[-1]["message"])

    def test_nvim_only_enabled_features(self):
        plan = Plan("server", modules={"nvim": ["python"]})
        r = health.Report()
        with patch("health.query", return_value="missing"), patch("health.shutil.which", return_value=None):
            health.development(r, plan)
        self.assertEqual(r.checks[0]["status"], "fail")
        self.assertIn("pyright-langserver", r.checks[1]["message"])
        self.assertNotIn("clangd", r.checks[1]["message"])

    def test_alias_uses_target_enablement(self):
        for state, status in (("enabled", "ok"), ("disabled", "fail")):
            r = health.Report()
            with patch("health.query", side_effect=["", state, "active"]) as probe:
                health.services(r, Plan("server", services={"alias.timer"}), True)
            self.assertIn("--property=UnitFileState", probe.call_args_list[1].args)
            self.assertEqual(r.checks[0]["status"], status)

    def test_timer_must_be_enabled_and_active(self):
        r = health.Report()
        with patch("health.query", side_effect=["", None, "active"]):
            health.services(r, Plan("server", user_services={"dotfiles-sync.timer"}), True)
        self.assertEqual(r.checks[0]["status"], "fail")

    def test_no_session_no_display_probe(self):
        r = health.Report()
        with patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": ""}), patch("health.query") as probe:
            health.desktop(r, Plan("generic", modules={"hyprland": []}))
        probe.assert_not_called()
        self.assertEqual(r.checks[0]["status"], "skip")
