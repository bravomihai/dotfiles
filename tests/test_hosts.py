import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import hosts

PROFILES = {"desktop", "laptop", "server"}


class HostTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, rel, text):
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_name_precedence(self):
        env = {"HOME": str(self.tmp), "XDG_CONFIG_HOME": str(self.tmp / "cfg")}
        self.assertNotEqual(hosts.name(env), "")
        # No pointer file: config.toml keeps the profile after the first run.
        self.write("cfg/dotfiles/host", "desktop\n")
        self.assertNotEqual(hosts.name(env), "desktop")
        self.assertEqual(hosts.name({**env, "DOTFILES_HOST": "pi"}), "pi")

    def test_load_and_roots(self):
        self.write("hosts/box.toml", 'profile = "desktop"\nextra = ["docker"]\nskip = ["cuda"]\n')
        host = hosts.load("box", PROFILES, self.tmp)
        self.assertEqual(host.roots(["bash", "cuda"]), ["bash", "docker"])
        self.assertIsNone(hosts.load("missing", PROFILES, self.tmp))
        self.assertIsNone(hosts.load("../etc", PROFILES, self.tmp))

    def test_load_rejects_bad_files(self):
        for text in ('profile = "nope"\n', 'profile = "desktop"\nskip = "x"\n', 'profile = "desktop"\nbogus = 1\n',
                     'profile = "desktop"\n[vars]\nmonitors = ["DP-1"]\n'):
            with self.subTest(text):
                self.write("hosts/bad.toml", text)
                with self.assertRaises(ValueError):
                    hosts.load("bad", PROFILES, self.tmp)

    def test_shipped_hosts_are_valid(self):
        profiles = {p.stem for p in (ROOT / "profiles").glob("*.toml")}
        for path in (ROOT / "hosts").glob("*.toml"):
            self.assertIsNotNone(hosts.load(path.stem, profiles))

    def test_named_profiles_and_legacy_aliases(self):
        profiles = {p.stem: hosts.read(p, {"variant", "modules", "settings"}) for p in (ROOT / "profiles").glob("*.toml")}
        for variant, name, alias in [("desktop", "blackpearl", "desktop"), ("laptop", "silentmary", "laptop"),
                                     ("server", "dutchman", "pi")]:
            self.assertEqual(hosts.suggest(profiles, variant), name)
            self.assertEqual(hosts.load(alias, profiles).profile, name)
            self.assertEqual(hosts.profile_name(variant, profiles), name)
            self.assertEqual(profiles[name]["variant"], variant)
        self.assertEqual(hosts.load("vm", profiles).profile, "dutchman")
        self.assertEqual(hosts.suggest({"mine": {"variant": "desktop"}}, "desktop"), "mine")
        self.assertEqual(hosts.profile_name("desktop", {"desktop", "blackpearl"}), "desktop")

    def test_detect(self):
        sysfs = self.tmp / "sys"
        self.assertEqual(hosts.detect(sysfs, "x86_64")[0], "desktop")
        self.assertEqual(hosts.detect(sysfs, "aarch64")[0], "server")
        self.write("sys/class/dmi/id/chassis_type", "3\n")
        self.assertEqual(hosts.detect(sysfs, "x86_64")[0], "desktop")
        self.write("sys/class/power_supply/BAT0/status", "Full")
        self.assertEqual(hosts.detect(sysfs, "x86_64"), ("laptop", "a battery is present"))
        self.write("sys/class/dmi/id/chassis_type", "10\n")
        self.assertEqual(hosts.detect(sysfs, "x86_64")[0], "laptop")

    def test_cli_uses_host_profile_without_flags(self):
        env = dict(os.environ, HOME=str(self.tmp), XDG_CONFIG_HOME=str(self.tmp / ".config"), XDG_STATE_HOME=str(self.tmp / ".local/state"),
                   GSETTINGS_BACKEND="memory", DOTFILES_HOST="pi")
        proc = subprocess.run([ROOT / "install.sh", "--dry-run", "--configs-only"], env=env, cwd=self.tmp,
                              input="\n" * 10, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("Profile: dutchman (from hosts/pi.toml)", proc.stdout)
        self.assertIn("Variant: server", proc.stdout)
        self.assertNotIn("hyprland", proc.stdout)


if __name__ == "__main__":
    unittest.main()
