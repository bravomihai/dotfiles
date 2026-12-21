"""Exercise the actual Hyprland session on a virtual display."""
import json
import os
import sys
import subprocess
import time
from pathlib import Path

from common import cmd, DISTRO, HOME, install, note, profile_home, skip


def variants(home, env):
    layout = json.loads((home / ".config/waybar/layout.jsonc").read_text())
    right = layout["modules-right"]
    variant = json.loads((home / ".local/state/dotfiles/selection.json").read_text())["variant"]
    assert ("custom/gpu" in right) == (variant == "desktop")
    assert ("battery" in right) == (variant == "laptop")
    assert (home / ".config/hypr/hardware.lua").is_symlink()


def wait_for(predicate, label, timeout=45):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := predicate():
            return result
        time.sleep(1)
    raise RuntimeError(f"Timed out waiting for {label}")


def session():
    local = HOME / ".config/bash/local.sh"
    local.parent.mkdir(exist_ok=True)
    local.write_text("""if [[ $(tty) == /dev/tty1 ]]; then
    export LIBGL_ALWAYS_SOFTWARE=1 AQ_NO_MODIFIERS=1 WLR_RENDERER_ALLOW_SOFTWARE=1
    export XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland
    exec start-hyprland >"$HOME/hypr.log" 2>&1
fi
""")
    override = "/etc/systemd/system/getty@tty1.service.d"
    cmd("sudo", "-n", "mkdir", "-p", override)
    cmd("sudo", "-n", "tee", override + "/lab.conf",
        data="[Service]\nExecStart=\nExecStart=-/sbin/agetty --autologin tester --noclear tty1 linux\n")
    cmd("sudo", "-n", "systemctl", "daemon-reload")
    cmd("sudo", "-n", "systemctl", "restart", "getty@tty1")
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    sock = wait_for(lambda: next((runtime / "hypr").glob("*/.socket.sock"), None), "Hyprland socket")
    os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = sock.parent.name
    display = wait_for(lambda: next((p for p in runtime.glob("wayland-*") if p.is_socket()), None), "Wayland")
    os.environ["WAYLAND_DISPLAY"] = display.name
    os.environ["XDG_CURRENT_DESKTOP"] = "Hyprland"
    cmd("systemctl", "--user", "import-environment", "XDG_CURRENT_DESKTOP", "WAYLAND_DISPLAY",
        "HYPRLAND_INSTANCE_SIGNATURE")
    cmd("systemctl", "--user", "start", "xdg-desktop-portal-hyprland.service", "xdg-desktop-portal.service")
    wait_for(lambda: subprocess.run(["pgrep", "-x", "waybar"], capture_output=True).returncode == 0, "Waybar")
    assert not cmd("hyprctl", "configerrors")
    assert json.loads(cmd("hyprctl", "-j", "monitors"))
    assert "prefer-dark" in cmd("gsettings", "get", "org.gnome.desktop.interface", "color-scheme")
    assert (HOME / ".config/qt6ct/qt6ct.conf").is_file()
    cmd("wpctl", "status")
    cmd("notify-send", "Dotfiles lab", "Wayland notification")
    cmd("pgrep", "-x", "mako")
    cmd("hyprctl", "dispatch", "exec", "kitty --title LAB-TERMINAL")
    def terminal():
        clients = json.loads(cmd("hyprctl", "-j", "clients", echo=False))
        return any(c["class"].lower() == "kitty" and c["mapped"] for c in clients)
    wait_for(terminal, "a mapped Kitty window")
    cmd("grim", HOME / "desktop.png")
    assert (HOME / "desktop.png").stat().st_size > 1000
    health = cmd("./install.sh", "--health", "--json", expected=(0, 1))
    (HOME / "desktop-health.json").write_text(health)
    for check in json.loads(health)["checks"]:
        if check["id"].startswith("desktop."):
            assert check["status"] == "ok", check
    note("Hyprland, Waybar, audio, portals, themes, notifications and Kitty verified")


def run():
    for name in ("silentmary", "blackpearl"):
        profile_home(name, variants)
    note("Desktop and laptop variants verified.")
    # Match the installer, including its exclusion of backports-only packages.
    sys.path.insert(0, "installer")
    import bootstrap
    available = bootstrap.detect().index()
    if not available:
        raise RuntimeError("Cannot determine Hyprland availability")
    if "hyprland" not in available:
        skip("Hyprland unavailable in the installer package index.")
    install("--profile", "generic")
    if DISTRO == "arch":
        cmd("sudo", "-n", "pacman", "-S", "--needed", "--noconfirm", "mesa", "libnotify", "grim",
            "ttf-dejavu", "polkit", timeout=600)


def after_reboot():
    # Start a new login after installing the audio stack and its user sockets.
    try:
        session()
    finally:
        cmd("sh", "-c", "tail -80 ~/hypr.log; sudo journalctl -b -u getty@tty1 --no-pager -n 16", expected=(0, 1))
