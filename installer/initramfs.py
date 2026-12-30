"""Initramfs adapters: the one place besides package backends that knows distro tooling.

A module with initramfs = true keeps per-tool files in initramfs/<tool>/etc/...;
only the detected tool's files are installed, and changing them rebuilds the image.
"""
from dataclasses import dataclass
from pathlib import Path
import shutil

from catalog import files


@dataclass(frozen=True)
class Tool:
    name: str
    binary: str
    rebuild: tuple
    inspect: str


TOOLS = (
    Tool("mkinitcpio", "mkinitcpio", ("sudo", "mkinitcpio", "-P"), "lsinitcpio"),
    Tool("dracut", "dracut", ("sudo", "dracut", "--regenerate-all", "--force"), "lsinitrd"),
    Tool("initramfs-tools", "update-initramfs", ("sudo", "update-initramfs", "-u", "-k", "all"), "lsinitramfs"),
)


def detect(which=shutil.which):
    """By installed binary, not by distro: some distros ship more than one tool."""
    return next((tool for tool in TOOLS if which(tool.binary)), None)


def smbus_driver(cpuinfo=None):
    """SMBus driver the RGB controllers sit behind, from the CPU vendor."""
    text = cpuinfo if cpuinfo is not None else Path("/proc/cpuinfo").read_text()
    vendor = next((line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("vendor_id")), "")
    driver = {"AuthenticAMD": "i2c_piix4", "HygonGenuine": "i2c_piix4", "GenuineIntel": "i2c_i801"}.get(vendor)
    return driver, vendor or "unknown"


def owed(state):
    """Exists from before the first hook file changes until the image is rebuilt. Without it, a failed
    rebuild would be forgotten: the next run finds the files in place and nothing left to do."""
    return state / "boot-image-pending"


def add_files(plan, items, tool, root, *, scope=None):
    """Add the detected tool's hook files to plan.system and remember which files feed the image."""
    feeding = set()
    for key in plan.modules:
        if (scope is not None and key not in scope) or not items[key].get("initramfs"):
            continue
        base = root / "modules" / key
        for rel, src in files(base / "system"):
            feeding.add(rel)
        if tool is None:
            continue
        for rel, src in files(base / "initramfs" / tool.name):
            if rel.parts[0] != "etc" or rel in plan.system:
                raise ValueError(f"Invalid initramfs target: {rel}")
            plan.system[rel] = src
            feeding.add(rel)
    return feeding
