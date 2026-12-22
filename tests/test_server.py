"""Server modules: manifests, capabilities and config syntax. Nothing here touches the host."""
import grp
import os
from pathlib import Path
import pwd
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import apply
from catalog import catalog, read, resolve


class ServerPlanTests(unittest.TestCase):
    def test_docker_is_usable_after_install(self):
        plan = resolve(catalog(), ["docker"], "server")
        self.assertIn("docker.service", plan.services)
        self.assertEqual(plan.groups, {"docker"})
        self.assertEqual(plan.package_names["debian"]["docker"], "docker.io")

    def test_server_profile_resolves_headless(self):
        modules = read(ROOT / "profiles/dutchman.toml", {"variant", "modules"})["modules"]
        plan = resolve(catalog(), modules, "server")
        self.assertFalse(plan.links.keys() & {Path(".config/hypr/hyprland.lua")})
        self.assertIn(Path("etc/systemd/journald.conf.d/10-dotfiles.conf"), plan.system)
        self.assertEqual(set(modules), {"bash", "git", "nvim", "journald", "autosync",
                                        "unattended-upgrades", "dnf-automatic"})
        self.assertFalse(plan.groups)
        self.assertTrue(plan.values["nvim"]["minimal"])
        self.assertEqual(plan.modules["nvim"], [])
        self.assertFalse(plan.packages & {"docker", "docker-compose", "pyright", "npm", "clang",
                                          "tree-sitter-cli", "imagemagick", "mermaid-cli", "arduino-cli"})

    def test_raspberry_pi_packages_update_by_themselves(self):
        plan = resolve(catalog(), ["unattended-upgrades"], "server")
        text = plan.system[Path("etc/apt/apt.conf.d/52raspberrypi-upgrades")].read_text()
        # As in "apt-cache policy" on the Pi: o=Raspberry Pi Foundation,n=trixie,c=main. Beta packages stay out.
        self.assertIn('"origin=Raspberry Pi Foundation,codename=${distro_codename},component=main";', text)

    def test_graphical_profiles_include_docker_and_full_editor(self):
        for name, variant in (("blackpearl", "desktop"), ("silentmary", "laptop")):
            spec = read(ROOT / f"profiles/{name}.toml", {"variant", "modules", "settings"})
            self.assertEqual(spec["variant"], variant)
            self.assertIn("docker", spec["modules"])
            plan = resolve(catalog(), ["nvim", "docker"], variant)
            self.assertTrue({"docker", "docker-compose", "pyright", "mermaid-cli"} <= plan.packages)
            self.assertIn("docker.service", plan.services)
            self.assertIn("docker", plan.groups)
            self.assertFalse(plan.values["nvim"]["minimal"])


class CapabilityTests(unittest.TestCase):
    def test_missing_groups(self):
        user = pwd.getpwuid(os.getuid()).pw_name
        primary = grp.getgrgid(pwd.getpwnam(user).pw_gid).gr_name
        self.assertEqual(apply.missing_groups({primary}, user), set())
        self.assertEqual(apply.missing_groups({"no-such-group-xyz"}, user), {"no-such-group-xyz"})

    @patch("apply.run")
    def test_join_and_reload(self, run):
        apply.join_groups({"docker"}, "someone")
        run.assert_called_once_with("sudo", "usermod", "-aG", "docker", "someone")
        run.reset_mock()
        with patch("apply.subprocess.run") as active:
            active.side_effect = lambda args: type("P", (), {"returncode": 0 if args[-1] == "a.service" else 3})()
            apply.reload_running({"a.service", "b.service"})
        run.assert_called_once_with("sudo", "systemctl", "reload-or-restart", "a.service")


class KernelTests(unittest.TestCase):
    @patch("apply.run")
    def test_services_only_enabled_after_kernel_upgrade(self, run):
        with patch("apply.kernel_replaced", return_value=True):
            apply.start_services({"docker.service"})
        run.assert_called_once_with("sudo", "systemctl", "enable", "docker.service")
        run.reset_mock()
        with patch("apply.kernel_replaced", return_value=False):
            apply.start_services({"docker.service"})
        run.assert_called_once_with("sudo", "systemctl", "enable", "--now", "docker.service")


if __name__ == "__main__":
    unittest.main()
