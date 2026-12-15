local features = require("dotfiles_options")
hl.env("XCURSOR_SIZE", "24")
hl.env("HYPRCURSOR_SIZE", "24")
if features.qt then hl.env("QT_QPA_PLATFORMTHEME", "qt6ct") end

hl.on("hyprland.start", function()
    hl.exec_cmd("swaybg -c '#000000'")
    hl.exec_cmd("systemctl --user start hyprpolkitagent")
    if features.bar then hl.exec_cmd("waybar") end
    if features.lock then hl.exec_cmd("hypridle") end
    if features.clipboard then hl.exec_cmd("wl-paste --watch cliphist store") end
end)
