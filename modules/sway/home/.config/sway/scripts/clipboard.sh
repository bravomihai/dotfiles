#!/bin/sh
# Pick an earlier clipboard entry with Rofi and copy it again (Super+Shift+V).
item=$(cliphist list | rofi -dmenu -i -no-custom -display-columns 2 -p Clipboard) &&
    printf '%s\n' "$item" | cliphist decode | wl-copy
