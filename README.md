# Arch Linux dotfiles

The installer uses Python 3.11+ (standard library), GNU Stow and pacman. Run it as your regular user on an up-to-date Arch installation. Use a trusted checkout. Inspect system files and package build recipes before approving changes.

## Minimal Arch installation

Start from an installed Arch system with networking, a regular user and sudo access. If Git is missing, install it before cloning.

```bash
sudo pacman -Syu --needed git
git clone https://github.com/bravomihai/dotfiles.git ~/dotfiles
cd ~/dotfiles
./install.sh --profile laptop
```

The launcher requests Python through pacman if missing. Preview, check, sync, removal and configs-only modes require an existing Python installation and never bootstrap packages. Stow is included automatically for modules with home links. A full package install uses `pacman -Syu --needed` and may upgrade the system. Review the transaction before confirming.

- If AUR packages are missing, the installer adds Git and base-devel. If yay is missing too, it clones [yay-bin](https://github.com/Jguer/yay#installation) in a temporary directory, displays the recipe and asks before running `makepkg -si` as your regular user.
- When ChatGPT is selected and chatgpt-bin is unavailable, the installer offers the [official Arch script](https://learn.chatgpt.com/docs/linux/linux-app). Review the temporary script before authorizing sudo. It sets up the signed OpenAI repository and runs a full system upgrade. Skip the ChatGPT and MIME modules to avoid this step.

## Start with a preview

```bash
./install.sh --list
./install.sh --profile desktop --dry-run
./install.sh --profile laptop --dry-run
./install.sh
```

Choose a profile, then edit all modules and features in one tree. All branches start collapsed. Expand a module and its options to inspect requirements. Returning to a profile restores your expanded branches. A named module with `-i` opens its tree directly. The shell prints a single plan after Enter. A dry run ends there. For a real installation press y to apply or Esc to edit again.

| Key | Action |
| --- | --- |
| ↑/↓ or j/k | Move between visible rows |
| → or l | Expand a branch or move to its first child |
| ← or h | Collapse a branch or move to its parent |
| t | Toggle the current branch |
| Space | Toggle a module or one of its features |
| a / n | Select all / clear all modules on a root row, or sibling features on a feature row |
| Home / End / Page Up / Page Down | Navigate long trees |
| Esc / q | Return to profile selection when available / quit |

`[x]` marks explicit selections, `[+]` marks automatic dependencies in red, and `[ ]` marks unselected rows. An arrow names the direct requesters. When a module becomes a dependency, the requesting branches take over even if you previously selected it separately. The installer drops that standalone selection, including when you select all or combine CLI modules. They return unchecked to their original position in the main list when the last requirement disappears. Automatic rows are read-only. Space and select-all never promote them to explicit selections. Disable the last requesting feature to release a dependency. You can then explicitly select the module on its own. A feature that enables one module doubles as its toggle. Expand it to edit that module’s options or see its requirements directly. Features enabling multiple modules show each target separately. Expand it to inspect further requirements. The detail line shows what the highlighted row needs. Changes are shared across branches and saved in memory for each profile. Editing a preset under an inactive module does not install it.

For example, disabling Waybar in Hyprland returns Waybar to the main list unchecked. You can then explicitly select it without Hyprland autostart. Under Waybar → Network indicator, clear Network menu on click to keep connection status without requesting networkmanager-dmenu, Rofi or Kitty through Waybar. Audio has separate scroll, mute and mixer actions. GPU is desktop-only. Brightness and battery are laptop-only. Clearing the launcher shortcut leaves Rofi in the plan while another feature needs it. Counts refer to unique modules. Removing a module from the plan does not uninstall it.

The installer uses the Neovim Obsidian Red palette with a 256-color fallback. Set NO_COLOR=1 to disable colors. Piped input and dumb terminals retain the numbered prompts.

| Command | Scope |
| --- | --- |
| `./install.sh nvim` | Full Neovim defaults including Python, TypeScript, C++, Arduino and Wayland clipboard |
| `./install.sh nvim -i` | Choose features before installing |
| `./install.sh kitty bash git` | Three modules, no desktop profile |
| `./install.sh hyprland --variant laptop -i` | Select Hyprland features with laptop hardware settings |
| `./install.sh --profile desktop docker` | Interactive desktop preset with Docker selected |
| `./install.sh --profile generic --configs-only` | User files only, requires Stow already installed |
| `./install.sh --check --profile laptop` | Compare the laptop defaults with the machine |
| `./install.sh --check` | Audit the last applied selection, exit 1 if changes are needed |
| `./install.sh --remove kitty --dry-run` | Preview which Kitty links would be detached |

Add `--dry-run` to preview a selection. An explicit profile with dry-run or check uses defaults unless `-i` is requested. Individual modules use their full defaults, the last selected variant or `generic` on first use. Adding `--variant desktop` explicitly selects the AOC monitor layout. A named profile sets its own variant.

## Sync after pulling changes

```bash
git pull --ff-only
./install.sh --sync --dry-run
./install.sh --sync
./install.sh --sync waybar
./install.sh --sync gtk
./install.sh --sync nvim kitty
```

Sync reads the active selection in `~/.local/state/dotfiles/selection.json`. It regenerates option files and restores missing or changed Stow links under your home directory. It never installs or removes packages, deploys system files, enables services, reloads applications or rewrites the selection. Existing conflicting files require confirmation and are backed up. Files already linked into this checkout reflect edits immediately. Restart or reload the affected application if needed.

GTK also syncs the current user's GSettings (`prefer-dark` and `Adwaita-dark`). Reopen applications to pick up the changes. If upgrading an older checkout with missing GTK dependencies, run `./install.sh gtk` once. Sync never installs missing dependencies. To restore system defaults, deselect GTK and run `gsettings reset org.gnome.desktop.interface color-scheme` and `gsettings reset org.gnome.desktop.interface gtk-theme`. The GTK 3 file remains linked until detached.

A named sync touches only those modules, including modules selected through a dependency. For example, syncing Waybar leaves Kitty, Rofi and Hyprland alone. Use a full sync to refresh dependencies too. Unsaved modules are rejected. After adding new packages or services, inspect `./install.sh --check` and run the interactive installer to apply them.

Interactive installations reopen with the last applied options for the selected variant. Each profile remembers its roots. Editing one module with `./install.sh waybar -i` preserves other roots. An explicit noninteractive install uses default features for the named modules. A preview, a check or cancelling the menu never saves changes. The active selection follows the last successful install. Branches start collapsed each time.

## First laptop run

On an up-to-date Arch Linux installation, check the actual hardware and loaded drivers first. The Aspire 7 target uses Intel Core i5 and GeForce RTX 3050 Ti. The laptop profile leaves GPU selection to the system and uses the preferred display mode at scale 1. It does not configure GPU drivers, networking services or a login manager.

```bash
cat /etc/os-release
cat /sys/class/dmi/id/product_name
uname -r
sudo pacman -Syu --needed git python pciutils
lspci -nnk | grep -EA3 'VGA|3D|Display'
ls /sys/class/backlight
systemctl is-active NetworkManager
./install.sh --profile laptop -i --dry-run
./install.sh --profile laptop
```

Run the installer as your regular user. After starting Hyprland, check the display, brightness controls and battery detection.

```bash
hyprctl monitors
brightnessctl --list
ls /sys/class/power_supply
./install.sh --check
```

## Existing desktop and recovery

The original top-level Stow directories remain in place for the existing PC. The new installer reads only `modules/` and `profiles/`. Changes to a legacy file after this migration snapshot do not update the new module. Compare them before switching. Avoid running the old Stow commands and the new installer on the same destinations.

1. Preview the desktop preset. Check the planned replacements, especially shell files, the Neovim lockfile and any new desktop dependencies.
2. Run `./install.sh --profile desktop` to migrate by choice. Existing regular files and old links are backed up under `~/.local/state/dotfiles/backups/install-*/` with their relative paths. Old links in backups point to the original source. Leave that source in place.
3. Inspect changes with `./install.sh --check`. The selection file tracks the active plan and saved choices for other variants. Use explicit modules for other audits. Use `--configs-only` to skip system and package checks.
4. To recover a file, inspect the backup and destination first. Detach the managed link, then copy its backup with `cp -a`. Stow failures trigger a best-effort rollback of home files. Package installation and system changes are separate, non-transactional steps.

`--remove` asks before unlinking exact module links. It keeps packages, system files, option files, dependencies and independent user edits. It checks dependencies in the last plan only. Reapplying a different selection does not prune previously installed modules. Profiles do not automatically restart the desktop or replace graphics drivers. Some running applications watch their own configuration files.

## Prerequisites and boundaries

- Keep the standard XDG configuration location under `~/.config`. Symlinked parent directories are rejected. Keep Git identity and signing settings in your existing `~/.gitconfig` or private `~/.gitconfig.local`. Bash sources optional `~/.config/bash/local.sh`.
- Use Neovim with native `vim.pack` support. The first launch may need network access for plugins. The lockfile is versioned. Per-project dependencies and Arduino board packages remain separate.
- Keep at least a terminal or launcher enabled on a fresh Hyprland session. Super+Q opens Kitty. Super+R and Super+Space open Rofi. The desktop GPU widget needs an existing NVIDIA driver. Laptop brightness control depends on hardware support. Configure network and power services for the host.
- The paccache module installs the service override and enables the packaged weekly timer. Two versions are kept except for cuda and chatgpt-bin, which keep one. Existing changed system files are copied to a private root backup before replacement. Inspect `systemctl cat paccache.service` after applying.
- OpenRGB is desktop-only. This installs the early unit, mkinitcpio hook and overlay config. It does not activate the boot hook, change kernel presets, regenerate initramfs or enable a second service. The hook needs the host's private files in `/etc/openrgb/` (Configuration.json, OpenRGB.json and profiles/industrial-minimalist.json). Keep these in a separate private backup. Verify I2C modules, the Qt plugin path and the kernel preset before activating on a different PC. The existing desktop already uses this setup.
- AUR, package and service changes are shown before confirmation. No packages are automatically uninstalled.

## Add a module

Create `modules/example/module.toml` and add files under `home/` relative to the user's home. Use `system/etc/` for regular root-owned configuration files installed with mode 0644. Do not put credentials here.

```toml
name = "Example"
category = "Development"
packages = ["git"]
dependencies = ["bash"]

[options.search]
name = "Text search"
packages = ["ripgrep"]
default = true
```

Optional fields include `aur`, `services`, `variants` (allowed variants) and `settings` (a generated Lua table under .config). Feature sections can use `modules` for optional dependencies. Variant-specific files live in `variants/laptop/home/` and additional dependencies in `variants/laptop/variant.toml`. Base and variant targets must be disjoint. The menu discovers modules automatically. Update profile TOML files to preselect a module.

## Tests

```bash
python3 -B -m unittest discover -s tests -v
```

Tests use temporary home directories, real Stow and, if installed, Hyprland's config verifier. They never install packages or activate system services.


### Nested features and Waybar

Declare a parent before its children. For example, `[options."network.menu"]` belongs to `[options.network]`. A disabled parent hides its children and excludes their packages and modules from the plan. Toggling it back restores their choices in the same session. Use `variants = ["laptop"]` to restrict an option and its descendants.

Waybar reads the generated `~/.config/waybar/layout.jsonc` alongside static widget definitions. Define widgets in display order with `widget` and `position` in `modules/waybar/module.toml`. Child actions merge their `config` into the widget when enabled and `disabled_config` when disabled. This lets the scroll option override Waybar's built-in volume controls. Preview with `./install.sh waybar -i --variant desktop --dry-run`.
