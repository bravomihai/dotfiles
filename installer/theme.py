"""Obsidian Red from Neovim's init.lua, with xterm-256 fallbacks."""
import os

# Each entry pairs a truecolor value with a palette index.
BLACK = ("000000", 16)
NORMAL = ("D4D4D4", 252)
ACCENT = ("FE4D4D", 203)
MUTED = ("999999", 246)
SELECTED = ("E5E5E5", 254)
BURGUNDY = ("752428", 88)
STATUS = ("C8C8C8", 251)
PANEL = ("292929", 235)


def styles():
    truecolor = (os.getenv("COLORTERM", "").lower() in ("truecolor", "24bit")
                 or os.getenv("TERM") in ("xterm-kitty", "xterm-direct"))
    plain = os.getenv("NO_COLOR") or os.getenv("TERM") in ("linux", "vt100")

    def color(channel, value):
        rgb, index = value
        if truecolor:
            return f"{channel};2;" + ";".join(str(c) for c in bytes.fromhex(rgb))
        return f"{channel};5;{index}"

    def pair(fg, bg):
        if plain:
            return "\033[7m" if bg == BURGUNDY else ""
        return f"\033[{color(38, fg)};{color(48, bg)}m"

    return {
        "normal": pair(NORMAL, BLACK),
        "focus": pair(SELECTED, BURGUNDY),
        "accent": pair(ACCENT, BLACK),
        "muted": pair(MUTED, BLACK),
        "status": pair(STATUS, PANEL),
    }
