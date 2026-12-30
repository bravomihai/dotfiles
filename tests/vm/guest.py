"""A disposable KVM guest. No libvirt state, shared host directories or SSH agent."""
import json
import os
import signal
from pathlib import Path
import re
import shlex
import socket
import subprocess
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
STOP = threading.Event()
TOOLS = {
    "arch": "sudo pacman -Syu --noconfirm --needed git tar python stow glib2 gsettings-desktop-schemas",
    "debian": "sudo apt-get update && sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y git tar python3 stow libglib2.0-bin gsettings-desktop-schemas",
    "debian-arm64": "sudo apt-get update && sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y git tar python3 stow libglib2.0-bin gsettings-desktop-schemas",
    "fedora": "sudo dnf -y install git-core tar python3 stow glib2 gsettings-desktop-schemas /usr/bin/script",
}


def run(cmd, *, log, timeout=600, data=None, check=True, output=None):
    """Bound external operations, including guest commands, and reap children on cancellation."""
    with log.open("ab") as stream:
        stream.write(("\n$ " + shlex.join(map(str, cmd)) + "\n").encode())
        stream.flush()
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=output or stream, stderr=stream,
                              start_new_session=True) as child:
            end = time.monotonic() + timeout
            try:
                while not STOP.is_set():
                    try:
                        child.communicate(data, timeout=1)
                        if check and child.returncode:
                            raise RuntimeError(f"{cmd[0]} exited {child.returncode}. See {log.name}")
                        return child.returncode
                    except subprocess.TimeoutExpired:
                        data = None
                        if time.monotonic() > end:
                            raise TimeoutError(f"{cmd[0]} timed out. See {log.name}")
                raise InterruptedError("Cancelled")
            finally:
                if child.poll() is None:
                    # A boot probe can have its own QEMU child. Stop the whole job.
                    try:
                        os.killpg(child.pid, signal.SIGTERM)
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass


def seed(work, log):
    key = work / "key"
    run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], log=log)
    user = dict(name="tester", sudo="ALL=(ALL) NOPASSWD:ALL", shell="/bin/bash",
                ssh_authorized_keys=[key.with_suffix(".pub").read_text().strip()])
    (work / "user-data").write_text("#cloud-config\n" + json.dumps({"users": [user]}) + "\n")
    run(["cloud-localds", work / "seed.iso", work / "user-data"], log=log)


def overlay(base, dest, log):
    run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", base, dest, "40G"], log=log)


def forwarded_port(info):
    match = re.search(r"TCP\[HOST_FORWARD\]\s+\S+\s+127\.0\.0\.1\s+(\d+)\s+\S+\s+22\b", info)
    if not match:
        raise RuntimeError("QEMU did not publish an SSH port")
    return int(match[1])


def machine(arch, work):
    """QEMU's command line for this CPU: KVM for the host's own, TCG emulation with UEFI for arm64."""
    if arch == "x86_64":
        return ["qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", "2", "-m", "4096", "-vga", "virtio"]
    from .images import firmware
    code = firmware()
    if code is None:
        raise RuntimeError("No arm64 UEFI firmware found (Arch: edk2-aarch64, Debian: qemu-efi-aarch64)")
    # A 64 MiB image is a flash device (Debian's AAVMF, Fedora's pflash.raw); a bare build (Arch) loads as -bios.
    load = (["-drive", f"if=pflash,format=raw,readonly=on,file={code}"] if code.stat().st_size == 64 << 20
            else ["-bios", str(code)])
    return ["qemu-system-aarch64", "-machine", "virt", "-cpu", "max", "-accel", "tcg,thread=multi",
            "-smp", "4", "-m", "4096", "-device", "virtio-gpu-pci", *load]


class Guest:
    def __init__(self, work, disk, out, debug=False, arch="x86_64", slowdown=1, extra=()):
        """extra: more QEMU arguments, for a scenario that needs its own hardware."""
        self.work, self.disk, self.out, self.debug, self.extra = work, disk, out, debug, extra
        self.arch, self.slowdown = arch, slowdown
        self.log = out / "run.log"
        self.process = None
        self.ssh = None

    def __enter__(self):
        # UNIX socket paths have a short length limit. Use a private, short directory.
        self.sockets = tempfile.TemporaryDirectory(prefix="lab-", dir="/tmp")
        self.monitor = Path(self.sockets.name) / "qmp"
        self.vnc = self.monitor.with_name("display")
        self.start()
        return self

    def start(self):
        """Power on. Also after a hibernated guest powered itself off: same disk, new QEMU, new SSH port."""
        self.monitor.unlink(missing_ok=True)
        cmd = [*machine(self.arch, self.work), *self.extra,
               "-display", "none", "-monitor", "none", "-no-user-config",
               "-qmp", f"unix:{self.monitor},server=on,wait=off",
               "-smbios", "type=1,serial=dotfiles-test-lab",
               "-drive", f"file={self.disk},if=virtio,format=qcow2",
               "-drive", f"file={self.work / 'seed.iso'},if=virtio,format=raw,readonly=on",
               "-nic", "user,model=virtio,hostfwd=tcp:127.0.0.1:0-:22",
               "-serial", f"file:{self.out / 'console.log'}"]
        if self.debug:
            cmd.extend(["-vnc", f"unix:{self.vnc}"])
        try:
            with self.log.open("ab") as log:
                self.process = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            self.wait(self.monitor.exists, 15, "QEMU monitor")
            port = forwarded_port(self.command("info usernet"))
            self.ssh = ["ssh", "-F", "/dev/null", "-i", str(self.work / "key"), "-p", str(port),
                        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
                        "-o", "StrictHostKeyChecking=accept-new", "-o", "HostKeyAlias=lab",
                        "-o", f"UserKnownHostsFile={self.work / 'known_hosts'}", "-o", "ConnectTimeout=4",
                        "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3"]
            self.ready()
        except BaseException:
            self.close()
            raise

    def command(self, command):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(8)
            sock.connect(str(self.monitor))
            with sock.makefile("rwb") as channel:
                json.loads(channel.readline())
                for msg in ({"execute": "qmp_capabilities"},
                            {"execute": "human-monitor-command", "arguments": {"command-line": command}}):
                    channel.write(json.dumps(msg).encode() + b"\n")
                    channel.flush()
                    while True:
                        response = json.loads(channel.readline())
                        if "error" in response:
                            raise RuntimeError(str(response["error"]))
                        if "return" in response:
                            break
                return response["return"]

    def wait(self, predicate, timeout, label):
        end = time.monotonic() + timeout * self.slowdown
        while not STOP.is_set():
            if self.process.poll() is not None:
                raise RuntimeError(f"QEMU exited while waiting for {label}. See run.log and console.log")
            if predicate():
                return
            if time.monotonic() > end:
                raise TimeoutError(f"Timed out waiting for {label}")
            STOP.wait(1)
        raise InterruptedError("Cancelled")

    def remote(self, command, timeout=600, **kwargs):
        return run([*self.ssh, "tester@127.0.0.1", command], log=self.log, timeout=timeout * self.slowdown, **kwargs)

    def answers(self, command):
        """A probe while the guest boots or shuts down. A hung SSH handshake means "not yet",
        not a failure: during shutdown sshd can accept a connection and never answer it."""
        try:
            return self.remote(command, check=False, timeout=12) == 0
        except TimeoutError:
            return False

    def ready(self):
        self.wait(lambda: self.answers("true"), 300, "SSH")
        self.remote("sudo -n grep -qx dotfiles-test-lab /sys/class/dmi/id/product_serial")

    def reboot(self):
        self.remote("cat /proc/sys/kernel/random/boot_id > ~/before-boot")
        self.remote("sudo -n systemctl reboot", check=False)
        self.wait(lambda: self.answers('test "$(cat ~/before-boot)" != "$(cat /proc/sys/kernel/random/boot_id)"'),
                  300, "a new boot ID")
        self.ready()
        # SSH may be up while Docker is still activating. Health checks inspect individual units.
        self.remote("systemctl is-system-running --wait || test $(systemctl is-system-running) = degraded",
                    timeout=180)

    def boot_id(self):
        path = self.work / "boot-id"
        with path.open("wb") as stream:
            self.remote("cat /proc/sys/kernel/random/boot_id /dev/shm/lab", output=stream)
        return path.read_text()

    def powered_off(self, timeout=90):
        """Wait for the guest to switch itself off."""
        end = time.monotonic() + timeout
        while self.process.poll() is None:
            if time.monotonic() > end:
                raise TimeoutError("The guest did not power off")
            if STOP.wait(1):
                raise InterruptedError("Cancelled")
        if self.process.returncode:
            raise RuntimeError(f"QEMU exited {self.process.returncode}. See run.log")

    def provision(self, distro, files):
        self.remote("cloud-init status --wait", timeout=240)
        self.remote(TOOLS[distro], timeout=1200)
        # Cloud-init already wrote networking and host keys. Never reprovision the snapshots.
        self.remote("sudo -n touch /etc/cloud/cloud-init.disabled")
        self.remote("mkdir -p ~/dotfiles && tar -xzf - -C ~/dotfiles", data=files)
        self.remote("sudo -n systemctl poweroff", check=False)
        self.process.wait(timeout=90)
        if self.process.returncode:
            raise RuntimeError("Guest did not shut down cleanly")

    def inspect(self):
        print(f"VNC console available at unix:{self.vnc}\nExit the SSH shell to discard this guest.", flush=True)
        subprocess.run([*self.ssh, "-tt", "tester@127.0.0.1"])

    def collect(self):
        for name, command in (("journal.log", "sudo -n journalctl -b --no-pager -n 350"),
                              ("installer.log", "cat ~/.local/state/dotfiles/logs/latest.log"),
                              ("desktop-debug.txt", "cat ~/desktop-debug.txt 2>/dev/null"),
                              ("health.json", "if test -f ~/desktop-health.json; then cat ~/desktop-health.json; "
                               "else cd dotfiles && ./install.sh --health --json; fi")):
            path = self.out / name
            with path.open("wb") as stream:
                self.remote(command, check=False, timeout=75, output=stream)
            if not path.stat().st_size:
                path.unlink()  # Only artifacts that say something.

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.sockets.cleanup()

    def __exit__(self, *_):
        self.close()
