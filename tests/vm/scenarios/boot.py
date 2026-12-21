"""Build from the checkout inside a guest. The host boots the exported pair disklessly."""
from pathlib import Path
import tomllib

from common import cmd, DISTRO, note, skip


def run():
    spec = tomllib.loads(Path("profiles/blackpearl.toml").read_text())
    assert spec["variant"] == "desktop" and "openrgb" in spec["modules"]
    if DISTRO == "debian":
        cmd("sudo", "-n", "apt-get", "install", "-y", "initramfs-tools")
        cmd("sudo", "-n", "cp", "-r", "modules/openrgb/initramfs/initramfs-tools/etc/.", "/etc/")
        cmd("sudo", "-n", "mkinitramfs", "-o", "/tmp/test.img")
        listing = cmd("sudo", "-n", "lsinitramfs", "/tmp/test.img", echo=False)
        assert "scripts/init-top/openrgb" in listing and "usr/bin/openrgb" not in listing
        note("Built initramfs-tools image and verified the missing-OpenRGB fallback.")
        skip("No packaged OpenRGB on the Debian baseline.")
    cmd("sudo", "-n", "env", "LAB_EXPORT_KERNEL=1", "tests/initramfs.sh", timeout=1200)
    note("Image built and inspected.")
