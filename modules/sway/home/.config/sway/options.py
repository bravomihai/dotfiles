#!/usr/bin/env python3
"""Apply this machine's dotfiles choices to the running Sway.

Sway's config has no conditions, so the generated dotfiles_options.json (menu options and settings)
is applied here through swaymsg: displays and optional bindings on every (re)load, and with
"start" the programs that run once per session.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "sway"
SCRIPTS = HERE / "scripts"


def outputs(monitors):
    for monitor in monitors:
        name = monitor.get("output", "")
        command = ["output", '"%s"' % name.removeprefix("desc:") if name else "*"]
        if monitor.get("mode", "preferred") != "preferred":
            command += ["mode", monitor["mode"] + ("" if monitor["mode"].endswith("Hz") else "Hz")]
        if monitor.get("position", "auto") != "auto":
            command += ["position", *monitor["position"].split("x", 1)]
        command += ["scale", str(monitor.get("scale", 1))]
        yield " ".join(command)


def bindings(o):
    if o.get("terminal"):
        yield "bindsym $mod+q exec kitty"
    if o.get("filemanager"):
        yield "bindsym $mod+e exec dolphin"
    if o.get("launcher"):
        yield "bindsym $mod+r exec rofi -show drun"
        yield "bindsym $mod+space exec rofi -show drun"
    if o.get("clipboard"):
        yield f"bindsym $mod+Shift+v exec {SCRIPTS}/clipboard.sh"
    if o.get("screenshots"):
        yield f"bindsym $mod+Shift+s exec {SCRIPTS}/screenshot.sh area"
        yield f"bindsym Print exec {SCRIPTS}/screenshot.sh"
    if o.get("emoji"):
        yield "bindsym $mod+Shift+e exec rofimoji --selector rofi --action copy"
    if o.get("media"):
        yield "bindsym --locked XF86AudioRaiseVolume exec wpctl set-volume -l 1 @DEFAULT_AUDIO_SINK@ 5%+"
        yield "bindsym --locked XF86AudioLowerVolume exec wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-"
        yield "bindsym --locked XF86AudioMute exec wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle"
        yield "bindsym --locked XF86AudioMicMute exec wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle"
        yield "bindsym --locked XF86AudioNext exec playerctl next"
        yield "bindsym --locked XF86AudioPause exec playerctl play-pause"
        yield "bindsym --locked XF86AudioPlay exec playerctl play-pause"
        yield "bindsym --locked XF86AudioPrev exec playerctl previous"
    if o.get("brightness_keys"):
        yield "bindsym --locked XF86MonBrightnessUp exec brightnessctl -e4 -n2 set 5%+"
        yield "bindsym --locked XF86MonBrightnessDown exec brightnessctl -e4 -n2 set 5%-"


def programs(o):
    if o.get("bar"):
        yield ["waybar"]
    if o.get("lock"):
        yield ["swayidle", "-w", "timeout", "300", "swaylock -f -c 000000",
               "before-sleep", "swaylock -f -c 000000"]
    if o.get("clipboard"):
        yield ["wl-paste", "--watch", "cliphist", "store"]


def main():
    o = json.loads((HERE / "dotfiles_options.json").read_text())
    if sys.argv[1:] == ["start"]:
        for argv in programs(o):
            subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return 0
    # $mod is a config variable; runtime commands need the key itself.
    commands = [c.replace("$mod", "Mod4") for c in [*outputs(o.get("monitors", [])), *bindings(o)]]
    failed = [c for c in commands
              if subprocess.run(["swaymsg", c], stdout=subprocess.DEVNULL, check=False).returncode != 0]
    for command in failed:
        print("swaymsg refused:", command, file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
