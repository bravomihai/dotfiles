-- Displays and hardware keys come from settings: module.toml defaults, then the variant, then the profile.
local settings = require("dotfiles_options")

for _, monitor in ipairs(settings.monitors) do
    hl.monitor(monitor)
end

if settings.brightness_keys then
    hl.bind("XF86MonBrightnessUp",   hl.dsp.exec_cmd("brightnessctl -e4 -n2 set 5%+"), { locked = true, repeating = true })
    hl.bind("XF86MonBrightnessDown", hl.dsp.exec_cmd("brightnessctl -e4 -n2 set 5%-"), { locked = true, repeating = true })
end
