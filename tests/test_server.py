"""Server modules: manifests, capabilities and config syntax. Nothing here touches the host."""
import grp
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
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
        modules = read(ROOT / "profiles/server.toml", {"variant", "modules"})["modules"]
        plan = resolve(catalog(), modules, "server")
        self.assertFalse(plan.links.keys() & {Path(".config/hypr/hyprland.lua")})
        targets = {str(p) for p in plan.system}
        for path in ("etc/dotfiles/nftables.conf",
                     "etc/systemd/journald.conf.d/10-dotfiles.conf"):
            self.assertIn(path, targets)
        # Both need something only the user has (a public key, the ntfy topic): README covers them.
        self.assertFalse({"ssh-hardening", "autosync-poke"} & set(modules))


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
            apply.deploy_system({}, {"docker.service"})
        run.assert_called_once_with("sudo", "systemctl", "enable", "docker.service")
        run.reset_mock()
        with patch("apply.kernel_replaced", return_value=False):
            apply.deploy_system({}, {"docker.service"})
        run.assert_called_once_with("sudo", "systemctl", "enable", "--now", "docker.service")


class SyntaxTests(unittest.TestCase):
    def test_nftables_ruleset_loads_twice(self):
        ruleset = ROOT / "modules/firewall/system/etc/dotfiles/nftables.conf"
        if not shutil.which("nft") or not shutil.which("unshare"):
            self.skipTest("nft or unshare missing")
        # A private network namespace: loads for real without touching the host's firewall.
        proc = subprocess.run(["unshare", "-rn", "sh", "-c", f"nft -f {ruleset} && nft -f {ruleset}"],
                              capture_output=True, text=True)
        if "Operation not permitted" in proc.stderr and "unshare" in proc.stderr:
            self.skipTest("user namespaces unavailable")
        self.assertEqual(proc.returncode, 0, proc.stderr)



if __name__ == "__main__":
    unittest.main()
