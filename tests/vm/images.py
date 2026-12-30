"""Only verified, pinned cloud images may back a lab disk."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

CACHE = Path(os.environ.get("VM_CACHE") or Path.home() / ".cache/dotfiles-vm").resolve()
IMAGES = {
    "arch": (
        "Arch-Linux-x86_64-cloudimg.qcow2",
        "https://geo.mirror.pkgbuild.com/images/v20261215.640028/Arch-Linux-x86_64-cloudimg.qcow2",
        "3de1de012f79d1a1f7b06be245563f37074f02502361016419e3dcb35e64cb29"),
    # "generic", not "genericcloud": the cloud kernel has no display drivers, so no desktop session could start.
    "debian": (
        "debian-13-generic-amd64.qcow2",
        "https://cloud.debian.org/images/cloud/trixie/20261217-2695/debian-13-generic-amd64-20261217-2695.qcow2",
        "92a8719093c4412930e76414d0a45cda31015dad9a655654a7b30e5aa59ac745"),
    # Emulated (TCG) on an x86_64 host: covers the Pi's architecture, several times slower than KVM.
    "debian-arm64": (
        "debian-13-generic-arm64.qcow2",
        "https://cloud.debian.org/images/cloud/trixie/20261217-2695/debian-13-generic-arm64-20261217-2695.qcow2",
        "0ed8a8ff784d9757c02a34b0208248996b4732fa3e63708c6a0f2bf17734f1eb"),
    "fedora": (
        "Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2",
        "https://download.fedoraproject.org/pub/fedora/linux/releases/45/Cloud/x86_64/images/"
        "Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2",
        "50bdc5e70f6a24f540932d15411c1c6ae9fcfa40fb990d876d83c5cc823b2ad0"),
}


# Guests whose CPU differs from the host's run under emulation. Everything else uses KVM.
ARCH = {"debian-arm64": "aarch64"}
# The default run skips emulated guests: they take several times longer. Name one with -d to include it.
DEFAULT = tuple(d for d in IMAGES if d not in ARCH)
# Timeouts scale for emulation; assertions never do.
SLOWDOWN = {"aarch64": 6}
# UEFI firmware for the arm64 "virt" machine, as Arch, Debian and Fedora package it.
FIRMWARE = ("/usr/share/edk2/aarch64/QEMU_EFI.fd", "/usr/share/edk2/aarch64/QEMU_CODE.fd",
            "/usr/share/AAVMF/AAVMF_CODE.fd", "/usr/share/edk2/aarch64/QEMU_EFI-pflash.raw")


def arch(distro):
    return ARCH.get(distro, "x86_64")


def slowdown(distro):
    return SLOWDOWN.get(arch(distro), 1)


def firmware():
    return next((Path(p) for p in FIRMWARE if Path(p).is_file()), None)


# UEFI for the x86_64 hibernate scenario: systemd keeps the image's location in an EFI variable.
OVMF = (("/usr/share/edk2/x64/OVMF_CODE.4m.fd", "/usr/share/edk2/x64/OVMF_VARS.4m.fd"),
        ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
        ("/usr/share/edk2/ovmf/OVMF_CODE.fd", "/usr/share/edk2/ovmf/OVMF_VARS.fd"))


def ovmf():
    return next((pair for pair in OVMF if all(Path(p).is_file() for p in pair)), None)


def verify(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Image checksum mismatch for {path.name}. Check the cache and pinned release.")


def fetch(distro):
    name, url, expected = IMAGES[distro]
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / name
    if path.is_file():
        verify(path, expected)
        return path
    with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
        part = Path(tmp) / name
        subprocess.run(["curl", "-fsSL", "--proto", "=https", "--retry", "3", "-o", part, url],
                       timeout=900, check=True)
        verify(part, expected)
        part.replace(path)
    return path
