package.path = (os.getenv("XDG_CONFIG_HOME") or os.getenv("HOME") .. "/.config") .. "/hypr/?.lua;" .. package.path
require("hardware")
require("appearance")
require("animations")
require("input")
require("rules")
require("autostart")
require("keybindings")
