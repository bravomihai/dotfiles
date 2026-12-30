"""Real hibernation, laptop variant. The host starts the guest again after each power-off (runner.hibernate)."""
import json
from pathlib import Path

from common import cmd, DISTRO, HOME, install, note, skip

GUARD = "/etc/dotfiles/hibernate"
DISK = "/dev/disk/by-id/virtio-labswap"
KEY = "/etc/lab.key"


def root(*args, **kwargs):
    return cmd("sudo", "-n", *args, **kwargs)


def refused(reason):
    text = cmd("sh", "-c", "hibernate --check 2>&1", expected=(1,), env={"PATH": f"{HOME}/.local/bin:/usr/bin"})
    assert reason in text, text


def run():
    if DISTRO != "arch":
        skip("The hibernate module is Arch-only.")
    root("swapoff", "-a")
    install("--variant", "laptop", "hibernate")
    assert Path(GUARD).stat().st_uid == 0
    refused("No swap on disk")
    # Unencrypted swap: the command refuses, and closing the lid must not write memory to it.
    root("mkswap", DISK)
    root("swapon", DISK)
    refused("isn't on LUKS encryption")
    root("mkdir", "-p", "/etc/systemd/sleep.conf.d")
    root("tee", "/etc/systemd/sleep.conf.d/99-lab.conf", data="[Sleep]\nHibernateDelaySec=15s\n")
    root("sh", "-c", "echo kept > /dev/shm/lab")  # root, or logind clears it at logout


def encrypt():
    """The usual Arch layout: a swap file on Btrfs on LUKS, opened in a systemd initramfs, no resume= anywhere."""
    root("swapoff", DISK)
    root("dd", "if=/dev/urandom", f"of={KEY}", "bs=64", "count=1", "status=none")
    root("chmod", "600", KEY)
    root("pacman", "-S", "--noconfirm", "--needed", "cryptsetup", "btrfs-progs", "polkit", timeout=600)
    root("cryptsetup", "luksFormat", "-q", "--pbkdf", "pbkdf2", DISK, KEY)
    root("cryptsetup", "open", "--key-file", KEY, DISK, "labcrypt")
    root("mkfs.btrfs", "-q", "/dev/mapper/labcrypt")
    root("mkdir", "-p", "/lab")
    uuid = root("cryptsetup", "luksUUID", DISK)
    # The cloud image brings its own unencrypted swap file.
    fstab = "".join(line for line in Path("/etc/fstab").read_text().splitlines(True) if " swap " not in " ".join(line.split()))
    # The initramfs opens the disk, so the real system only mounts it.
    root("tee", "/etc/fstab", data=fstab + "/dev/mapper/labcrypt /lab btrfs defaults 0 0\n/lab/swapfile none swap defaults 0 0\n")
    root("mount", "/lab")
    root("btrfs", "filesystem", "mkswapfile", "--size", "6G", "/lab/swapfile")
    root("chmod", "700", "/lab")
    root("tee", "/etc/mkinitcpio.conf", data=f"""MODULES=(btrfs)
FILES=({KEY})
HOOKS=(base systemd modconf kms keyboard sd-vconsole block sd-encrypt filesystems fsck)
""")
    # The virtual GPU can't come back from hibernation and floods the journal.
    args = f"modprobe.blacklist=virtio_gpu rd.luks.name={uuid}=labcrypt rd.luks.key={uuid}={KEY}"
    root("sed", "-i", f's|^GRUB_CMDLINE_LINUX="|&{args} |', "/etc/default/grub")
    assert args in Path("/etc/default/grub").read_text()
    root("grub-mkconfig", "-o", "/boot/grub/grub.cfg")
    root("mkinitcpio", "-P", timeout=600)


def ready():
    assert "resume=" not in Path("/proc/cmdline").read_text()
    assert "/lab/swapfile" in Path("/proc/swaps").read_text()
    out = cmd("sh", "-c", "hibernate --check", env={"PATH": f"{HOME}/.local/bin:/usr/bin"})
    assert "Ready to hibernate" in out, out
    report = json.loads(cmd("./install.sh", "--health", "--json", "hibernate", expected=(0, 1)))
    checks = {c["id"]: c for c in report["checks"]}
    assert checks["boot.hibernate"]["status"] == "ok", checks
    root("sh", "-c", "echo kept > /dev/shm/lab")  # root, or logind clears it at logout


def done():
    note("Refused missing and unencrypted swap; the lid only suspended on it. With a swap file on LUKS, "
         "the command and suspend-then-hibernate both powered off and came back to the same session.")
