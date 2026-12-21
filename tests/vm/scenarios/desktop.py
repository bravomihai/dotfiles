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
    saved = json.loads((home / ".local/state/dotfiles/selection.json").read_text())
    variant, profile = saved["variant"], saved["profile"]
    assert ("custom/gpu" in right) == (variant == "desktop")
    assert ("battery" in right) == (variant == "laptop")
    # One static hardware.lua everywhere; the profile's monitors and the variant's keys arrive as values.
    hardware = home / ".config/hypr/hardware.lua"
    assert hardware.resolve() == Path("modules/hyprland/home/.config/hypr/hardware.lua").resolve()
    options = (home / ".config/hypr/dotfiles_options.lua").read_text()
    assert ('"desc:' in options) == (profile == "blackpearl"), options
    assert ('["brightness_keys"] = true' in options) == (variant == "laptop"), options


def wait_for(predicate, label, timeout=45):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := predicate():
            return result
        time.sleep(1)
    raise RuntimeError(f"Timed out waiting for {label}")


def session():
    # Guest-only: the autologin shell on tty1 starts the session (login shells read /etc/profile.d).
    cmd("sudo", "-n", "tee", "/etc/profile.d/zz-lab-hyprland.sh", data="""if [ "$(tty)" = /dev/tty1 ] && [ "$USER" = tester ]; then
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
    # Hyprland 0.57's Lua config takes Lua dispatchers, as the repository's keybindings do.
    cmd("hyprctl", "dispatch", 'hl.dsp.exec_cmd("kitty --title LAB-TERMINAL")')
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
    note("Desktop and laptop variants and profile hardware files verified.")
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


DIAGNOSTICS = (
    "env | grep -E '^(XDG_|WAYLAND|HYPRLAND|DBUS)' | sort",
    "ls -la \"$XDG_RUNTIME_DIR\" \"$XDG_RUNTIME_DIR\"/hypr/* 2>&1",
    "Hyprland --version 2>&1 | head -3",
    "hyprctl instances 2>&1",
    "hyprctl configerrors; echo \"exit $?\"",
    "hyprctl -j monitors 2>&1 | head -40",
    "pgrep -a -u \"$USER\" 'Hypr|hypr|waybar|mako|pipewire|wireplumber|xdg-desktop' 2>&1",
    "systemctl --user --no-pager status 2>&1 | head -60",
    "journalctl --user -b --no-pager -n 120 2>&1",
    "tail -120 ~/hypr.log 2>&1",
    "sudo -n journalctl -b -u getty@tty1 --no-pager -n 20",
)


def diagnose():
    """Everything needed to tell readiness, sockets, environment and config apart, in one file."""
    with (HOME / "desktop-debug.txt").open("w") as out:
        for command in DIAGNOSTICS:
            p = subprocess.run(["bash", "-c", command], capture_output=True, text=True, timeout=30)
            out.write(f"$ {command}\n{p.stdout}{p.stderr}\n")


def after_reboot():
    # Start a new login after installing the audio stack and its user sockets.
    try:
        session()
    except BaseException:
        diagnose()
        raise
