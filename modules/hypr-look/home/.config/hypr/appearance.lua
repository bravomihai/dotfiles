-- Window look: gaps, borders, rounding, shadow, blur. Without this file Hyprland's defaults apply.
hl.config({
    general = {
        gaps_in  = 5,
        gaps_out = { top = 10, right = 20, bottom = 20, left = 20 },

        border_size = 2,

        col = {
            active_border   = "rgba(ffffffff)",
            inactive_border = "rgba(666666ff)",
        },
    },

    decoration = {
        rounding       = 10,
        rounding_power = 2,

        active_opacity   = 1.0,
        inactive_opacity = 1.0,

        shadow = {
            enabled      = true,
            range        = 4,
            render_power = 3,
            color        = 0xee1a1a1a,
        },

        blur = {
            enabled   = true,
            size      = 3,
            passes    = 1,
            vibrancy  = 0.1696,
        },
    },
})
