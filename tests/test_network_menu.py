"""The network menu's rofi: Enter without a match must do nothing, but a Wi-Fi password is typed freely."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "modules/networkmanager-dmenu/home/.config/networkmanager-dmenu/bin/rofi"
TOGGLE = ROOT / "modules/waybar/home/.config/waybar/scripts/toggle-network-menu.sh"


class NetworkMenuTests(unittest.TestCase):
    def test_only_the_password_prompt_takes_typed_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            home, stubs = tmp / "my home", tmp / "bin"
            (home / ".config/networkmanager-dmenu/bin").mkdir(parents=True)
            (home / ".config/networkmanager-dmenu/bin/rofi").symlink_to(WRAPPER)
            stubs.mkdir()
            # Stands in for networkmanager_dmenu: it finds rofi through PATH and adds its own arguments.
            for name, body in {
                "networkmanager_dmenu": 'rofi "$@" -dmenu -p "Net "; rofi "$@" -dmenu -p Passphrase -password; '
                                        'rofi "$@" -dmenu -p Passphrase; rofi "$@" -dmenu -p "DELETE \'Passphrase\'?"',
                "rofi": 'echo "$@"',
            }.items():
                (stubs / name).write_text(f"#!/bin/sh\n{body}\n")
                (stubs / name).chmod(0o755)
            env = dict(os.environ, HOME=str(home), XDG_RUNTIME_DIR=str(tmp), PATH=f"{stubs}:{os.environ['PATH']}")
            output = subprocess.run([TOGGLE], env=env, capture_output=True, text=True, timeout=10, check=True).stdout
            pid = f"-pid {tmp}/waybar-network-menu.rofi.pid -dmenu -p"
            self.assertEqual(output.splitlines(), [
                f"-no-custom {pid} Net ", f"{pid} Passphrase -password", f"{pid} Passphrase",
                f"-no-custom {pid} DELETE 'Passphrase'?"])


if __name__ == "__main__":
    unittest.main()
