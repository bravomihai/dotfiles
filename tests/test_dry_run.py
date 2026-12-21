import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PROFILES = sorted(p.stem for p in (ROOT / "profiles").glob("*.toml"))


class DryRunTests(unittest.TestCase):
    """Every profile must preview, packages included, without a TTY, sudo or touching HOME.

    Container CI runs this on each distro with its real package index, so it is also the per-distro profile check."""

    def test_every_profile_previews_cleanly(self):
        self.assertTrue(PROFILES)
        for profile in PROFILES:
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as home:
                env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=home + "/.config", XDG_STATE_HOME=home + "/.local/state",
                           GSETTINGS_BACKEND="keyfile", SUDO_ASKPASS="/bin/false")
                env.pop("DISPLAY", None)
                env.pop("WAYLAND_DISPLAY", None)
                proc = subprocess.run(
                    [ROOT / "install.sh", "--profile", profile, "--dry-run"],
                    env=env, cwd=home, stdin=subprocess.DEVNULL, capture_output=True,
                    text=True, timeout=30, start_new_session=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertIn("Variant:", proc.stdout)
                # gsettings' keyfile backend may create empty dirs on read. An unprivileged dnf5 query caches
                # repository metadata in ~/.cache/libdnf5 and logs to $XDG_STATE_HOME/dnf5.log. Nothing else may appear.
                dnf_cache, dnf_log = Path(home, ".cache/libdnf5"), Path(home, ".local/state/dnf5.log")
                written = [p for p in Path(home).rglob("*")
                           if (not p.is_dir() or p.is_symlink()) and not p.is_relative_to(dnf_cache) and p != dnf_log]
                self.assertEqual(written, [], f"{profile} dry run wrote to HOME")


if __name__ == "__main__":
    unittest.main()
