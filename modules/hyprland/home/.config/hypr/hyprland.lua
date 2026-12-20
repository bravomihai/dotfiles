package.path = (os.getenv("XDG_CONFIG_HOME") or os.getenv("HOME") .. "/.config") .. "/hypr/?.lua;" .. package.path
require("hardware")
require("general")
-- Appearance pieces are separate modules (Window look, Animations, Qt dark theme): load what's installed.
local dir = (os.getenv("XDG_CONFIG_HOME") or os.getenv("HOME") .. "/.config") .. "/hypr/"
for _, part in ipairs({ "appearance", "animations", "qt" }) do
    local file = io.open(dir .. part .. ".lua")
    if file then
        file:close()
        require(part)
    end
end
require("input")
require("rules")
require("autostart")
require("keybindings")
