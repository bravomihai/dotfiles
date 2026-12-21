#!/usr/bin/env bash
# VM layer (DESIGN.md §9): boot a cloud image with cloud-init, do a real install of the
# dutchman profile, then verify services, --sync and --health after reboot.
# Needs qemu-system-x86_64, qemu-img, cloud-localds (cloud-image-utils), ssh and /dev/kvm.
# Usage: tests/vm.sh debian|arch   (downloads the image into $VM_CACHE, default ~/.cache/dotfiles-vm)
set -euo pipefail
distro=${1:?debian or arch}
case "$distro" in
    debian) url=https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2 ;;
    arch) url=https://geo.mirror.pkgbuild.com/images/latest/Arch-Linux-x86_64-cloudimg.qcow2 ;;
    *) echo "unknown distro $distro" >&2; exit 2 ;;
esac
src=$(cd -- "$(dirname -- "$0")/.." && pwd)
cache=${VM_CACHE:-$HOME/.cache/dotfiles-vm}
work=$(mktemp -d)
trap 'kill "$(cat "$work/pid" 2>/dev/null)" 2>/dev/null || true; rm -rf "$work"' EXIT
mkdir -p "$cache"
base="$cache/${url##*/}"
if [[ ! -f $base ]]; then
    curl -fL --retry 3 -o "$base.part" "$url"
    mv "$base.part" "$base"
fi

qemu-img create -q -f qcow2 -F qcow2 -b "$base" "$work/disk.qcow2" 20G
ssh-keygen -q -t ed25519 -N "" -f "$work/key"
cat > "$work/user-data" <<CLOUD
#cloud-config
users:
  - name: tester
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    ssh_authorized_keys: ["$(cat "$work/key.pub")"]
packages: [git, rsync]
CLOUD
cloud-localds "$work/seed.iso" "$work/user-data"
qemu-system-x86_64 -enable-kvm -m 4096 -smp 2 -display none -daemonize -pidfile "$work/pid" \
    -drive file="$work/disk.qcow2",if=virtio -drive file="$work/seed.iso",if=virtio,format=raw \
    -nic user,model=virtio,hostfwd=tcp:127.0.0.1:2222-:22 -serial file:"$work/console.log"

ssh_vm() { ssh -q -i "$work/key" -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
               -o ConnectTimeout=5 tester@127.0.0.1 "$@"; }
for _ in $(seq 120); do ssh_vm true 2>/dev/null && break; sleep 5; done
ssh_vm 'cloud-init status --wait >/dev/null; sudo true' || { tail -50 "$work/console.log"; exit 1; }
rsync -a --exclude .git -e "ssh -q -i $work/key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null" \
    "$src/" tester@127.0.0.1:dotfiles/

# The launcher installs nothing itself, so bring Python first, as the README tells a human to.
ssh_vm 'command -v python3 >/dev/null || { command -v pacman >/dev/null && sudo pacman -Sy --noconfirm python; }'
# Line-mode prompts: top-level modules, nvim features, then the final confirmation.
ssh_vm 'cd dotfiles && printf "\n\ny\n" | DOTFILES_HOST=vm ./install.sh' ||
    { ssh_vm 'tail -n 80 ~/.local/state/dotfiles/logs/latest.log'; exit 1; }
# Reboot like a person would after an install (new kernel, new groups), then wait for SSH.
ssh_vm 'sudo systemctl reboot' || true
sleep 15
for _ in $(seq 60); do ssh_vm true 2>/dev/null && break; sleep 5; done
# Services the plan enabled must be running, and the plan must have converged.
ssh_vm 'for unit in docker.service dotfiles-firewall.service; do systemctl is-active --quiet "$unit" ||
        { echo "inactive: $unit"; exit 1; }; done; systemctl --user is-active --quiet dotfiles-sync.timer'
# Verify structured diagnostics after reboot. Older distro Neovim builds may lack vim.pack.
ssh_vm 'cd dotfiles && DOTFILES_HOST=vm python3 -' <<'PY'
import json
from pathlib import Path
import subprocess

def sync(*args):
    run = subprocess.run(["./install.sh", "--sync", "--json", *args], input="", capture_output=True,
                         text=True, timeout=90)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


# First prove convergence, then repair a missing link and check idempotence.
state = Path.home() / ".local/state/dotfiles/selection.json"
saved = state.read_bytes()
preview = sync("--dry-run")
assert preview["status"] == "preview" and not any(preview[k] for k in ("files", "settings", "pending")), preview
link = Path.home() / ".bashrc"
assert link.is_symlink()
link.unlink()
assert sync("--dry-run")["files"] == [".bashrc"] and not link.exists()
repaired = sync()
assert repaired["status"] == "ok" and repaired["files"] == [".bashrc"] and link.is_file(), repaired
again = sync()
assert again["status"] == "ok" and not again["files"] and not again["settings"], again
assert state.read_bytes() == saved
print("VM sync verified")

run = subprocess.run(["./install.sh", "--health", "--json"], capture_output=True, text=True, timeout=90)
assert run.returncode in (0, 1), run.stderr
report = json.loads(run.stdout)
assert run.returncode == int(report["status"] == "fail")
assert report["schema_version"] == 1
assert report["scope"]["profile"] == "dutchman"
checks = {c["id"]: c for c in report["checks"]}
for key in ("configuration.links", "configuration.generated", "configuration.system",
            "services.system.docker.service", "services.system.dotfiles-firewall.service",
            "services.user.dotfiles-sync.timer", "services.groups"):
    assert checks[key]["status"] == "ok", checks[key]
for key, check in checks.items():
    if check["status"] == "fail":
        print(check)
        assert key == "development.nvim"
print("VM diagnostics", report["counts"])
PY
echo "VM $distro: install converged"
