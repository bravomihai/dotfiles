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
    "fedora": (
        "Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2",
        "https://download.fedoraproject.org/pub/fedora/linux/releases/45/Cloud/x86_64/images/"
        "Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2",
        "50bdc5e70f6a24f540932d15411c1c6ae9fcfa40fb990d876d83c5cc823b2ad0"),
}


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
