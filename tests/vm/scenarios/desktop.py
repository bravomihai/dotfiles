"""Exercise the actual desktop session, Hyprland or the Sway that stands in for it, on a virtual display."""
import json
import os
import sys
import subprocess
import time
from pathlib import Path

from common import cmd, DISTRO, EMULATED, HOME, install, note, profile_home, SLOWDOWN, skip


def compositor(home):
    return "sway" if (home / ".config/sway/config").exists() else "hyprland"


def variants(home, env):
    layout = json.loads((home / ".config/waybar/layout.jsonc").read_text())
    right = layout["modules-right"]
    saved = json.loads((home / ".local/state/dotfiles/selection.json").read_text())
    variant, profile = saved["variant"], saved["profile"]
    assert ("custom/gpu" in right) == (variant == "desktop")
    assert ("battery" in right) == (variant == "laptop")
    # Both compositors' widgets are listed; Waybar drops the one that isn't running.
    assert {"hyprland/workspaces", "sway/workspaces"} <= set(layout["modules-left"]), layout
    if compositor(home) == "sway":
        # The profile asked for Hyprland; this machine can't have it, so Sway stands in and Hyprland's files stay out.
        assert "sway" in saved["roots"] and "hyprland" not in saved["roots"], saved["roots"]
        assert not (home / ".config/hypr/hardware.lua").exists()
        values = json.loads((home / ".config/sway/dotfiles_options.json").read_text())
        assert values["monitors"] == [{"output": "", "mode": "preferred", "position": "auto", "scale": 1}], values
        assert values["brightness_keys"] == (variant == "laptop"), values
        return
    # One static hardware.lua everywhere; the profile's monitors and the variant's keys arrive as values.
    hardware = home / ".config/hypr/hardware.lua"
    assert hardware.resolve() == Path("modules/hyprland/home/.config/hypr/hardware.lua").resolve()
    options = (home / ".config/hypr/dotfiles_options.lua").read_text()
    assert ('"desc:' in options) == (profile == "blackpearl"), options
    assert ('["brightness_keys"] = true' in options) == (variant == "laptop"), options


def wait_for(predicate, label, timeout=45):
    end = time.monotonic() + timeout * SLOWDOWN
    while time.monotonic() < end:
        if result := predicate():
            return result
        time.sleep(1)
    raise RuntimeError(f"Timed out waiting for {label}")


def autologin(start):
    # Guest-only: the autologin shell on tty1 starts the session (login shells read /etc/profile.d).
    cmd("sudo", "-n", "tee", "/etc/profile.d/zz-lab-desktop.sh", data=f"""if [ "$(tty)" = /dev/tty1 ] && [ "$USER" = tester ]; then
    export LIBGL_ALWAYS_SOFTWARE=1 AQ_NO_MODIFIERS=1 WLR_RENDERER_ALLOW_SOFTWARE=1 WLR_RENDERER=pixman WLR_NO_HARDWARE_CURSORS=1
    {start}
fi
""")
    override = "/etc/systemd/system/getty@tty1.service.d"
    cmd("sudo", "-n", "mkdir", "-p", override)
    cmd("sudo", "-n", "tee", override + "/lab.conf",
        data="[Service]\nExecStart=\nExecStart=-/sbin/agetty --autologin tester --noclear tty1 linux\n")
    cmd("sudo", "-n", "systemctl", "daemon-reload")
    cmd("sudo", "-n", "systemctl", "restart", "getty@tty1")


def common_checks():
    assert "prefer-dark" in cmd("gsettings", "get", "org.gnome.desktop.interface", "color-scheme")
    assert (HOME / ".config/qt6ct/qt6ct.conf").is_file()
    cmd("wpctl", "status")
    cmd("notify-send", "Dotfiles lab", "Wayland notification")
    cmd("pgrep", "-x", "mako")


def screenshot_and_health(label):
    cmd("grim", HOME / "desktop.png")
    assert (HOME / "desktop.png").stat().st_size > 1000
    health = cmd("./install.sh", "--health", "--json", expected=(0, 1))
    (HOME / "desktop-health.json").write_text(health)
    for check in json.loads(health)["checks"]:
        if check["id"].startswith("desktop."):
            assert check["status"] == "ok", check
    note(f"{label}, Waybar, audio, portals, themes, notifications and Kitty verified")


def hyprland_session():
    autologin('export XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland\n    exec start-hyprland >"$HOME/hypr.log" 2>&1')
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
    common_checks()
    # Hyprland 0.57's Lua config takes Lua dispatchers, as the repository's keybindings do.
    cmd("hyprctl", "dispatch", 'hl.dsp.exec_cmd("kitty --title LAB-TERMINAL")')
    def terminal():
        clients = json.loads(cmd("hyprctl", "-j", "clients", echo=False))
        return any(c["class"].lower() == "kitty" and c["mapped"] for c in clients)
    wait_for(terminal, "a mapped Kitty window")
    screenshot_and_health("Hyprland")


def sway_session():
    autologin('exec "$HOME/.local/bin/sway-session" >>"$HOME/sway.log" 2>&1')
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    sock = wait_for(lambda: next((p for p in runtime.glob("sway-ipc.*.sock") if p.is_socket()), None), "Sway socket")
    os.environ["SWAYSOCK"] = str(sock)
    display = wait_for(lambda: next((p for p in runtime.glob("wayland-*") if p.is_socket()), None), "Wayland")
    os.environ["WAYLAND_DISPLAY"] = display.name
    os.environ["XDG_CURRENT_DESKTOP"] = "sway"
    # The session started through sway-session, which loads ~/.config/environment.d (the Qt theme).
    pid = cmd("pgrep", "-u", "tester", "-x", "sway").split()[0]
    # Sway can carry file capabilities (realtime scheduling), which makes its /proc entries root-only.
    environ = cmd("sudo", "-n", "cat", f"/proc/{pid}/environ", echo=False).split("\0")
    assert "QT_QPA_PLATFORMTHEME=qt6ct" in environ and "XDG_CURRENT_DESKTOP=sway" in environ, environ
    # Sway exports its environment to systemd itself; portals then start on demand.
    wait_for(lambda: "SWAYSOCK=" in cmd("systemctl", "--user", "show-environment", echo=False), "Sway's environment in systemd")
    wait_for(lambda: cmd("systemctl", "--user", "is-active", "graphical-session.target", expected=(0, 3), echo=False) == "active",
             "an active graphical session")
    cmd("systemctl", "--user", "start", "xdg-desktop-portal-wlr.service", "xdg-desktop-portal.service")
    wait_for(lambda: subprocess.run(["pgrep", "-x", "waybar"], capture_output=True).returncode == 0, "Waybar")
    assert json.loads(cmd("swaymsg", "-r", "-t", "get_version"))["major"] >= 1
    assert any(o["active"] for o in json.loads(cmd("swaymsg", "-r", "-t", "get_outputs")))
    # options.py applies the values file (outputs, the menu's bindings); every swaymsg command must be accepted.
    cmd("python3", HOME / ".config/sway/options.py")
    common_checks()
    cmd("swaymsg", "exec", "kitty --title LAB-TERMINAL")
    def views(node):
        yield node
        for child in node.get("nodes", []) + node.get("floating_nodes", []):
            yield from views(child)
    def terminal():
        tree = json.loads(cmd("swaymsg", "-r", "-t", "get_tree", echo=False))
        return any(n.get("app_id") == "kitty" and n.get("visible") for n in views(tree))
    wait_for(terminal, "a mapped Kitty window")
    screenshot_and_health("Sway")


def session():
    if compositor(HOME) == "sway":
        sway_session()
    else:
        hyprland_session()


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
    if EMULATED:
        skip("Session skipped: this guest's CPU is emulated, and a software-rendered desktop there adds nothing "
             "the native guests don't already prove. The variant and profile files above were checked.")
    if not {"hyprland", "sway"} & available:
        skip("Neither Hyprland nor Sway is in the installer package index.")
    # Exercise an explicit variant without personal display settings or AUR prompts.
    wm = "hyprland" if "hyprland" in available else "sway"
    look = ["hypr-look", "hypr-animations"] if wm == "hyprland" else []
    wanted = ["bash", "git", "nvim", "gtk", "qt", "waybar", "mako", "docker", wm, *look]
    # Named modules fail loudly when unusable, so leave out what this distro can't run, as a profile would.
    import catalog
    import main
    backend = bootstrap.detect()
    catalog.BACKEND = backend.name
    installed = backend.installed()
    catalog.INSTALLABLE = lambda package, names: bootstrap.installable(backend, package, names, installed, available)
    items = catalog.catalog()
    usable = [m for m in wanted if main.usable(items, m, "generic")]
    assert {"bash", "git", "nvim", "docker", "waybar", wm} <= set(usable), usable
    install("--variant", "generic", *usable)
    # Without networkmanager-dmenu (Debian, Fedora) the network widget opens nmtui instead of the rofi menu.
    click = json.loads((HOME / ".config/waybar/layout.jsonc").read_text())["network"]["on-click"]
    assert ("toggle-network-menu" in click) == ("networkmanager-dmenu" in available), click
    assert compositor(HOME) == wm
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
    "pgrep -a -u \"$USER\" 'Hypr|hypr|sway|waybar|mako|pipewire|wireplumber|xdg-desktop' 2>&1",
    "systemctl --user --no-pager status 2>&1 | head -60",
    "journalctl --user -b --no-pager -n 120 2>&1",
    "tail -120 ~/hypr.log 2>&1",
    "swaymsg -t get_version 2>&1; swaymsg -t get_outputs 2>&1 | head -40",
    "tail -120 ~/sway.log 2>&1",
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
        cmd("systemctl", "is-enabled", "docker.service")
        cmd("systemctl", "is-active", "docker.service")
        assert "docker" in cmd("id", "-Gn").split()
        cmd("docker", "info", "--format", "{{.ServerVersion}}")
        cmd("sh", "-c", "docker compose version || docker-compose version")
        note("Docker, Compose and group access verified.")
        session()
    except BaseException:
        diagnose()
        raise
