#!/usr/bin/env bash
set -euo pipefail

runtime_dir=${XDG_RUNTIME_DIR:?}
menu_pidfile="$runtime_dir/waybar-network-menu.rofi.pid"

exec 9>"$runtime_dir/waybar-network-menu.lock"
if flock -n 9; then
    # Keep the lock in the wrapper so a connection editor can outlive the menu.
    # The first folder holds a rofi that ignores Enter when nothing matches.
    PATH="$HOME/.config/networkmanager-dmenu/bin:$PATH" networkmanager_dmenu -pid "$menu_pidfile" 9>&-
    exit
fi

if menu_pid=$(cat -- "$menu_pidfile" 2>/dev/null) &&
   [[ "$menu_pid" =~ ^[1-9][0-9]*$ ]] &&
   [[ $(cat "/proc/$menu_pid/comm" 2>/dev/null) == rofi ]] &&
   grep -zFxq -- "$menu_pidfile" "/proc/$menu_pid/cmdline" 2>/dev/null; then
    kill -TERM "$menu_pid" 2>/dev/null || true
fi
