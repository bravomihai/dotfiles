#!/bin/sh
# Print: the whole screen to the clipboard. "area" (Super+Shift+S): a region picked with slurp.
if [ "$1" = area ]; then
    region=$(slurp) || exit 0
    grim -g "$region" - | wl-copy
else
    grim - | wl-copy
fi
