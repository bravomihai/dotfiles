# Linux dotfiles

One repo for a desktop, a laptop and a headless server on any Linux distro. The installer uses Python 3.11+ (standard library) and GNU Stow. Packages go through the distro's own manager: pacman (plus AUR), apt or dnf, picked from `/etc/os-release`. Any other distro gets user files only. Run it as your regular user from a trusted checkout, and inspect system files and package recipes before approving changes. The design and its open questions are in [docs/DESIGN.md](docs/DESIGN.md).

## First run

Start from an installed system with networking, a regular user and sudo access. Install Git and Python 3.11+ with your package manager, then clone into `~/dotfiles` (the auto-sync units expect that path).

```bash
git clone https://github.com/bravomihai/dotfiles.git ~/dotfiles
cd ~/dotfiles
./install.sh
```

The launcher installs nothing itself. Without Python it prints the right install command for your distro and stops. Stow is included automatically for modules with home links. Package names in modules are the common upstream names; `[package_names.<distro or backend>]` maps the exceptions. A package your distro doesn't have is listed under "Skipped packages" and never aborts the run. On pacman a package install uses `pacman -Syu --needed` and may upgrade the system. Review the transaction before confirming.

- Modules a machine can't run (wrong variant, CPU, or package manager) drop out of a profile with a "Not available here" note. Explicitly named modules fail instead.
- If AUR packages are missing, the installer adds Git and base-devel. On Arch the System section also offers AUR helper (yay), ticked in `blackpearl` and `silentmary`, which builds yay-bin even when nothing else needs the AUR; it is skipped when any yay is already installed. If yay is missing when AUR packages are planned, it clones [yay-bin](https://github.com/Jguer/yay#installation) in a temporary directory, displays the recipe and asks before running `makepkg -si` as your regular user.

## My profiles

A **variant** sets the device type, hardware defaults and available modules. A **profile** gives a name to a variant, a set of preselected modules and that machine's setting values. You can have several profiles for the same variant. All four below include Bash, Git, Neovim and auto-sync.

| Profile | Variant | What I use it for |
| --- | --- | --- |
| [`blackpearl`](profiles/blackpearl.toml) | `desktop` | My Hyprland desktop with two 180 Hz AOC monitors (1440p and 1080p), the NVIDIA Waybar widget, early OpenRGB and yay on Arch. |
| [`silentmary`](profiles/silentmary.toml) | `laptop` | My Aspire 7 with Hyprland, the panel’s preferred mode, brightness keys, battery and brightness indicators in Waybar, and yay on Arch. |
| [`dutchman`](profiles/dutchman.toml) | `server` | My headless Raspberry Pi with Docker, an nftables firewall, Tailscale, a journal size limit and automatic updates on apt or dnf. |
| [`generic`](profiles/generic.toml) | `generic` | A starting point for other Hyprland machines. It uses the display’s preferred mode and skips my monitor layout, GPU widget and early RGB setup. |

## Make it yours

Fork the repo, then on your first machine:

```text
clone your fork ──▶ ./install.sh ──▶ pick a profile in the menu ──▶ save it as your own ──▶ commit, signed
                         │
                         └─ writes ~/.config/dotfiles/config.toml (this machine's profile)
                            and allowed_signers (your signing key), never anything in the repo
```

Nothing has to exist before the first run: everything under `~/.config/dotfiles/` is generated.

### 1. Set up the first machine

```bash
git clone git@github.com:YOU/dotfiles.git ~/dotfiles
cd ~/dotfiles
./install.sh
```

Pick the closest profile (for a desktop with other monitors, `generic`), adjust modules and features, review the plan and apply it. The installer records the profile in `config.toml`, so later runs and auto-sync keep using it without asking.

### 2. Save your profile

From `~/dotfiles`, the snippet below turns the active selection into `profiles/my-workstation.toml` (rename it to taste; it refuses to overwrite a file).

```bash
python3 - <<'PY'
import json
import os
from pathlib import Path

state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
selection = json.loads((state / "dotfiles/selection.json").read_text())
with Path("profiles/my-workstation.toml").open("x") as profile:
    print("variant =", json.dumps(selection["variant"]), file=profile)
    print("modules =", json.dumps(selection["roots"]), file=profile)
PY
```

`modules` lists what you picked directly; dependencies are resolved again on every machine. Feature toggles stay with the machine's saved selection. Add your machine's own values under `[settings.<module>]` (see [Values and settings](#values-and-settings)):

```toml
variant = "generic"
modules = ["bash", "git", "nvim", "hyprland", "waybar"]

[settings.hyprland]
monitors = [
    { output = "desc:Vendor Model Serial", mode = "2560x1440@144", position = "0x0", scale = 1 },
]
```

### 3. Commit it and switch to it

```bash
git add profiles/my-workstation.toml
git commit -S -m "feat(profiles): add my-workstation"
./install.sh --profile my-workstation
git push
```

`--profile` also updates `config.toml`. On the next machine, clone the fork and run `./install.sh --profile my-workstation` (or pick it in the menu). To preselect it from the hostname instead, add `hosts/<hostname>.toml` with `profile = "my-workstation"`.

## Start with a preview

```bash
./install.sh --list
./install.sh --profile blackpearl --dry-run
./install.sh --profile silentmary --dry-run
./install.sh --profile dutchman --dry-run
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

For example, clearing Rofi launcher in Hyprland releases Rofi unless another feature still needs it. Under Bar (Waybar) → Network indicator, clear Network menu on click to keep connection status without requesting networkmanager-dmenu, Rofi or Kitty through Waybar. Audio has separate scroll, mute and mixer actions. GPU is desktop-only. Brightness and battery are laptop-only. Clearing the launcher shortcut leaves Rofi in the plan while another feature needs it. Counts refer to unique modules. Removing a module from the plan does not uninstall it.

The installer uses the Neovim Obsidian Red palette with a 256-color fallback. Set NO_COLOR=1 to disable colors. Piped input and dumb terminals retain the numbered prompts.

| Command | Scope |
| --- | --- |
| `./install.sh nvim` | Full Neovim defaults including Python, TypeScript, C++, Arduino and Wayland clipboard |
| `./install.sh nvim -i` | Choose features before installing |
| `./install.sh kitty bash git` | Three modules, no desktop profile |
| `./install.sh hyprland --variant laptop -i` | Select Hyprland features with laptop hardware settings |
| `./install.sh --profile blackpearl docker` | Interactive desktop preset with Docker selected |
| `./install.sh --profile generic --configs-only` | User files only, requires Stow already installed |
| `./install.sh --diff --dry-run --profile silentmary` | Compare the `silentmary` defaults with the machine |
| `./install.sh --health` | Diagnose the last installation and suggest fixes |
| `./install.sh --remove kitty --dry-run` | Preview which Kitty links would be detached |

Add `--dry-run` to preview a selection. A profile preview uses defaults unless you pass `-i`. Individual modules use their full defaults, the last selected variant or `generic` on first use, and keep the saved profile's own files. A named profile sets its own variant.

## What a run looks like

In a terminal the plan is a short summary, every question comes first (your sudo password once, before the menu; then the plan and the yay-bin recipe if needed), and then each step is one line with a spinner or a bar:

The module menu starts with one closed row per section (Shell, Desktop, Appearance, Development, System, from each module's `category`), each with a `[x]`/`[-]`/`[ ]` mark and how many of its modules are ticked. Space on a section ticks or unticks all of it; → opens it and lists its modules by name, and ← goes back to the section. Modules stay closed too: nothing under them shows until you open one. A menu for named modules (`./install.sh nvim -i`) skips the sections and lists them directly.

Package names live in the module menu, not in the plan. Open a module with → and its packages are listed under it, by the name this distro uses (`docker.io` on Debian, `docker` on Arch), each marked `new`, `installed` or `not packaged here`. A package that more than one module needs carries the number of modules in brackets, e.g. `git (3)`; one used by a single module has no number. Highlight a package to see which modules need it. Modules whose core packages this distro doesn't have (Hyprland on Debian, for example) aren't offered at all.

```text
▾ [-] Development  2/6
├─ ▾ [x] Neovim
│  ├─ neovim  · new
│  ├─ git (3)  · installed
│  ├─ mermaid-cli  · not packaged here
│  ├─ [x] Python LSP
```

The plan then only counts them, and the log lists every name:

```text
Packages (apt): 26 new, 2 not packaged here
```

```text
 ✓ Packages          26/26
 ✓ User files            9/9
 ✓ System files          3/3
 ⠹ System services   docker, fail2ban
```

The Packages count is the packages from the plan, not everything the package manager pulls in. While it downloads you see a bar and a percentage (downloads are shared between packages, so they can't be counted one by one); then the counter ticks as each of your packages is installed. Dependencies install in between, so it can pause on one number and then jump.

Every run that applies something writes everything to `~/.local/state/dotfiles/logs/install-<time>.log`, and `latest.log` next to it points at the newest one (the last 20 runs are kept). The run ends with `Full log: <path>` and, on its own last line, `Done (3m12s)` with the total time; each step's own time is in the log. The log starts with the command and the full plan (every file and package), then each step with the commands it ran, all their output, their exit codes and the result, so you (or an agent) can read what happened without scrolling the terminal:

```bash
less ~/.local/state/dotfiles/logs/latest.log
```

When the plan lists `Groups`, log out and back in after the run: group membership only applies to new logins, so until then `docker ps` says permission denied.

If a step fails you see its last 20 lines and the log path. Since you already confirmed the exact package list, the package manager's own prompt is answered for you, and AUR packages build without yay's diff menus. Use `--dry-run` to print the full plan without applying changes.

On a bare text console (a tty before any desktop, or a serial line), the kernel prints its own messages straight onto the screen, past any redirect: Docker loading its network modules, journald restarting. For the whole run the installer turns the console's kernel log level down to emergencies only (`dmesg -n 1`) and puts the old level back afterwards, even after a failure or Ctrl+C. The messages still land in `journalctl -k`. In a terminal emulator or over SSH the level is left alone. Since the sudo password is asked before the menu, this covers the menu too (`--dry-run`, `--health`, `--sync` and `--configs-only` never ask for it; their menu repaints itself every second on a text console instead).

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

A named sync touches only those modules, including modules selected through a dependency. For example, syncing Waybar leaves Kitty, Rofi and Hyprland alone. Use a full sync to refresh dependencies too. Unsaved modules are rejected.

After applying user changes, sync verifies the links, generated files and desktop preferences. It also checks for missing packages, system files that differ, inactive or disabled units and missing groups. This runs even if your user files were already current. Review any manual actions with `./install.sh --diff --dry-run` and run `./install.sh` when you want to apply them.

For scripts, use `./install.sh --sync --json`. It writes one JSON report to stdout and sends progress to stderr. It refuses to overwrite conflicting edits. Use plain `--sync` to review those interactively.

| Report status | Meaning |
| --- | --- |
| `preview` | You passed `--dry-run`. The report lists proposed user changes and outstanding system work. |
| `ok` | User settings verified. No manual actions were found. |
| `pending` | User settings verified. The `pending` object groups remaining actions by package, file, service or group. |

All three results exit 0. Check the exit code before reading JSON. A conflict, failed apply or failed verification stops the run with a nonzero exit code. Schema version 1 also includes `files`, `settings`, `conflicts` and `skipped_packages`. Packages unavailable in the local index appear separately from installable packages.

Auto-sync calls `--sync --json` once after a verified update. It uses `pending` for notifications and keeps its retry marker if the run fails or the report is invalid.

The installer keeps the last successful selection for each variant. Interactive runs restore its feature choices and, when the profile also matches, its top-level modules. Editing one module with `./install.sh waybar -i` preserves other roots. An explicit noninteractive install uses default features for the named modules. Previews, health reports and cancelled runs leave the selection untouched. The active selection follows the last successful install. Branches start collapsed each time.

## First laptop run

On an up-to-date Arch Linux installation, check the actual hardware and loaded drivers first. The Aspire 7 target uses Intel Core i5 and GeForce RTX 3050 Ti. The `silentmary` profile leaves GPU selection to the system and uses the preferred display mode at scale 1. It does not configure GPU drivers, networking services or a login manager.

```bash
cat /etc/os-release
cat /sys/class/dmi/id/product_name
uname -r
sudo pacman -Syu --needed git python pciutils
lspci -nnk | grep -EA3 'VGA|3D|Display'
ls /sys/class/backlight
systemctl is-active NetworkManager
./install.sh --profile silentmary -i --dry-run
./install.sh --profile silentmary
```

Run the installer as your regular user. After starting Hyprland, check the display, brightness controls and battery detection.

```bash
hyprctl monitors
brightnessctl --list
ls /sys/class/power_supply
./install.sh --health
```

## Your own apps

The installer sets up the system, not your apps. It installs only what the selected modules need. Browsers, password managers, chat clients and the like are yours to install with your package manager, and there is no list of personal packages to keep in sync.

## Which profile a machine gets

```text
config.toml profile ──(missing)──▶ hosts/<name>.toml ──(missing)──▶ menu, with a hardware guess
```

After the first run the profile lives in `~/.config/dotfiles/config.toml`, and `./install.sh --profile NAME` changes it. A commit can never change which profile a machine uses. Before that file exists, `hosts/<name>.toml` can preselect one: the name comes from `$DOTFILES_HOST`, then the hostname. The shipped host names `desktop`, `laptop` and `pi` select `blackpearl`, `silentmary` and `dutchman`, and the `vm` test host also uses `dutchman`. A host file sets `profile`, adds `extra` modules and removes `skip` modules.

Without either, the menu suggests `silentmary` for a portable chassis or battery, `dutchman` for other aarch64 machines and `blackpearl` otherwise. You can change the suggestion before continuing. Older `--profile` commands using `desktop`, `laptop` or `server` still work. A profile file with the exact requested name takes precedence.

## Machine settings: config.toml

`~/.config/dotfiles/config.toml` holds what only this machine decides. The installer writes it on every successful run and fills in anything missing; edit it by hand whenever you like.

```toml
profile = "my-workstation"

[autosync]
enabled = true            # false pauses auto-sync on this machine
remote = "origin"         # which remote to pull from
branch = "main"           # which branch this machine follows
notify = ""               # optional ntfy topic URL for phone notifications
```

It lives outside the repo on purpose: if it were committed, one pushed commit could point every machine at another remote. `remote` and `branch` default to the checkout's upstream at the first run. A checkout on a different branch than `branch` is left alone, with a notification.

## Signing and trust

Auto-sync only applies commits signed by a key this machine trusts, and that list is the machine's own `~/.config/dotfiles/allowed_signers`, never a file in the repo. A commit can't vouch for itself.

The installer writes that file once, from your Git signing key, so set one up before the first run if you want auto-sync:

```bash
git config --global gpg.format ssh
git config --global user.signingkey ~/.ssh/id_ed25519.pub   # or the key itself, or a 1Password agent key
git config --global commit.gpgsign true
```

`user.signingkey` can be a public key file, a private key path with its `.pub` next to it, or the literal `ssh-ed25519 AAAA…` key. Without one, the install works as usual and auto-sync stays off, with a hint; set the key and rerun `./install.sh`. The file is never overwritten afterwards. To trust another key (a second laptop that signs with its own key), add a line to it by hand:

```text
* namespaces="git" ssh-ed25519 AAAA…
```

Git identity (`user.name`, `user.email`) and the signing settings belong in your own `~/.gitconfig`. The Git module never touches it.

## Keep your fork up to date

Pull upstream changes locally so the merge commit is signed by you. GitHub's **Sync fork** button creates the merge on GitHub, unsigned, and every machine's auto-sync then refuses it.

```bash
git remote add upstream https://github.com/bravomihai/dotfiles.git   # once
git fetch upstream
git merge -S upstream/main
git push
```

Resolve conflicts in your own profile files in your favour; everything else is shared. Going the other way, take a forker's commit by re-signing it:

```bash
git fetch https://github.com/THEM/dotfiles.git main
git cherry-pick -S <commit>
```

Their signature doesn't carry over (your machines don't trust their key), so cherry-pick with `-S` and review what you take: once you sign it, every machine of yours applies it.

## Values and settings

A module declares the values a machine may change in `module.toml`, with a default:

```toml
[settings.monitors]
default = [{ output = "", mode = "preferred", position = "auto", scale = 1 }]
delivery = "include"
```

The value a machine gets stacks in three layers, and the last one wins:

```text
module default ──▶ variant (variants/<v>/variant.toml [settings]) ──▶ profile ([settings.<module>])
```

So Hyprland uses the display's preferred mode everywhere, laptops turn on `brightness_keys`, and one desktop profile lists its exact monitors. Only declared settings are accepted, with the same type as their default, so a typo fails instead of being ignored. There is no templating and there are no `.local` override files; a config file is either linked as is or generated from declared values.

## Diagnose an installation

Use `./install.sh --health` to diagnose problems with the running setup. Even when all managed files match, Neovim might lack `vim.pack.add` or Hyprland might miss a monitor.

| Command | What it inspects |
| --- | --- |
| `./install.sh --health` | The last applied selection. On a new machine it uses the profile from `config.toml` or the host file if present, otherwise it reports basic system health. |
| `./install.sh --health --profile blackpearl` | The named profile’s defaults, including matching host overrides. Substitute `silentmary`, `dutchman`, `generic` or a custom profile. |
| `./install.sh --health nvim` | Neovim and its dependencies, including the language servers selected for the current variant. |
| `./install.sh --health waybar --variant laptop` | A module for a specific variant. Saved features for that variant take precedence over defaults. |
| `./install.sh --health --json` | The report as a single JSON document for scripts and VM tests. You can also add `--json` to the scoped commands above. |

Run it as your usual user. It never prompts for sudo, installs packages, starts services, fetches Git updates or applies fixes. It checks the local package database, managed links, generated settings, system files, failed units, enabled timers and group membership. The selected modules determine which additional checks run.

- Run desktop checks from a Hyprland terminal to include configuration errors, active monitors, Waybar, audio and desktop portals.
- Neovim runs with a temporary home and no user configuration or plugins. The report checks for the native package API and looks for selected toolchain executables on `PATH`.
- For early OpenRGB, the report checks the boot request, the default initramfs when readable, and the current boot journal for driver order and profile loading. Missing evidence is reported separately. Your private lighting settings stay untouched.
- Auto-sync checks the timer entry point, trusted Git signatures, pending retries and the last fetched upstream. Run `git fetch` separately if you need a fresh comparison.

Each check has an `id`, `status`, `message` and optional remedy in `fix`. A `warn` calls for review, such as a custom system file. A `skip` means the check was unavailable or inapplicable, such as a private boot image. A `fail` identifies a problem such as a broken link. Exit status is **0** for a report without failures, **1** for any failure and **2** for invalid arguments. JSON schema version 1 includes `scope`, `status`, `counts` and `checks`. Inspect the individual results when your automation requires a check to have run and passed.

## Drift, undo and new config

| Command | What it does |
| --- | --- |
| `./install.sh --diff --dry-run` | Exit 1 if anything differs |
| `./install.sh --diff` | A unified diff per drifted link, option file and `/etc` file. In a terminal, choose keep repo, keep local (copied into the module) or skip per item |
| `./install.sh --restore --list` | Earlier runs, newest last |
| `./install.sh --restore [RUN] --dry-run` | Preview undoing a run (default: the latest) |
| `./install.sh --unmanaged` | Config in `~` and `~/.config` that no module owns and `ignore.toml` doesn't exclude |
| `./install.sh --adopt .config/foot` | Copy it into a new `modules/foot`, link it back. Never commits; refuses anything secret-looking |

## Recovery

Every module lives under `modules/`, every preset under `profiles/` and every machine under `hosts/`.

1. Preview first. Check the planned replacements, especially shell files, the Neovim lockfile and any new dependencies.
2. Every run that changes home files gets `$XDG_STATE_HOME/dotfiles/backups/install-<timestamp>-*/` (default `~/.local/state`). It holds `manifest.json` and copies of replaced files under `files/`.
3. `./install.sh --restore` removes what that run created and puts back what it replaced. Files edited since are kept and reported. The saved selection stays in place. Run `./install.sh --diff --dry-run` afterwards. Backups never live in the repo, so `git clean` can't eat them.
4. Stow failures trigger a best-effort rollback of home files. Package installation and system changes are separate, non-transactional steps. `/etc` files that get replaced are copied to `/var/backups-dotfiles.*` first.

`--remove` asks before unlinking exact module links. It keeps packages, system files, option files, dependencies and independent user edits. It checks dependencies in the last plan only. Reapplying a different selection does not prune previously installed modules. Profiles do not automatically restart the desktop or replace graphics drivers. Some running applications watch their own configuration files.

## Prerequisites and boundaries

- Keep the standard XDG configuration location under `~/.config`. Symlinked parent directories are rejected. Keep Git identity and signing settings in your own `~/.gitconfig`. The Git module only links shared defaults and aliases to `~/.config/git/config`, which Git reads first, and never touches `~/.gitconfig`. There are no `.local` override files: per-machine values are settings in your profile, and anything else of yours stays in files the installer doesn't manage.
- Use Neovim with native `vim.pack` support. The first launch may need network access for plugins. The lockfile is versioned. Per-project dependencies and Arduino board packages remain separate.
- Hyprland's own features are what it starts and binds: terminal, launcher, starting Waybar, notifications, idle and lock, clipboard, screenshots, emoji, media. How things look is the Appearance section, each piece optional: Dark theme (GTK apps), Dark theme (Qt apps), Window look (gaps, borders, rounding, blur), Animations, Bar (Waybar layout and widgets) and Notifications (Mako). Leave one out and that part runs with the program's own defaults; `hyprland.lua` loads `appearance.lua`, `animations.lua` and `qt.lua` only when they are installed. Saved selections from before this split keep everything they installed.
- Node.js offers pnpm as an option (off by default; not packaged on Debian, so hidden there).
- Keep at least a terminal or launcher enabled on a fresh Hyprland session. Super+Q opens Kitty. Super+R and Super+Space open Rofi. The desktop GPU widget needs an existing NVIDIA driver. Laptop brightness control depends on hardware support. Configure network and power services for the host.
- The paccache module installs the service override and enables the packaged weekly timer. Two versions are kept except for cuda, which keeps one. Existing changed system files are copied to a private root backup before replacement. Inspect `systemctl cat paccache.service` after applying.
- OpenRGB (early RGB) is desktop-only and x86_64-only. It installs the early unit plus hooks for whichever initramfs tool is installed (mkinitcpio, dracut or initramfs-tools). The hooks pick the SMBus driver from the CPU vendor (AMD `i2c_piix4`, Intel `i2c_i801`) and find the Qt offscreen plugin for the Qt version OpenRGB uses. When these files change, the plan shows the rebuild command and runs it after you confirm. Activation stays yours: with mkinitcpio point a preset's `default_config` at `/etc/mkinitcpio-openrgb.conf`; with mkinitcpio or dracut add `rd.systemd.wants=openrgb-early.service` to the kernel command line; with initramfs-tools add `openrgb.early`. Keep the fallback image without the hook. The early service loads the profile named `early-rgb`. On upgrades, the installer reads the old service’s profile name and copies its settings into a missing `early-rgb.json` before replacing the service. It keeps both files private and leaves the original intact. An existing configured target wins. An empty or invalid target, an unrecognized service, or a missing required source stops migration for manual review. In `--diff` choose all changed boot files together. On fresh systems the installer creates `/etc/openrgb/profiles/early-rgb.json` empty (it sets no LEDs) only when it doesn't exist, and never touches it after that. To set your boot lights: run `sudo openrgb --config /etc/openrgb`, set the colours, save the profile as `early-rgb` (overwrite), then rebuild the initramfs. That run also writes Configuration.json and OpenRGB.json next to it, which the hooks need too; keep `/etc/openrgb/` in a private backup. OpenRGB 1.0 and later save it as `profiles/early-rgb.json`; the 1.0 release candidates (Fedora 45 ships 1.0rc2) and 0.9 save a binary `/etc/openrgb/early-rgb.orp` instead and ignore the JSON seed, so on those versions early RGB does nothing until you save the profile once. The hooks pack whichever file exists, and skip early RGB, still building the image, when neither does.
- `dutchman` includes Docker (service enabled, you join the `docker` group, log out and back in), an nftables firewall in its own table that always keeps port 22 open, Tailscale (`tailscale up` stays manual), a journald size cap, automatic updates on apt or dnf, and auto-sync. On a headless box run `sudo loginctl enable-linger $USER` once so user timers run without a login.
- Auto-sync: a user timer fetches hourly and after boot (daily on servers). It fast-forwards only when the checkout is clean, not ahead, and the new tip verifies against this machine's own `~/.config/dotfiles/allowed_signers`, then runs `--sync --json`. It retries an interrupted application on the next clean run at the same commit. Sync refreshes generated files automatically only when they still match their last installation manifest. Local edits require interactive review. It never runs sudo. Pending package or system work shows up in a notification (on the desktop, and on your phone if `[autosync] notify` in `config.toml` holds an ntfy topic URL). Remote, branch and on/off are in the same file; see [Signing and trust](#signing-and-trust).
- AUR, package and service changes are shown before confirmation. No packages are automatically uninstalled.

## Add a module

Create `modules/example/module.toml` and add files under `home/` relative to the user's home. Use `system/etc/` for regular root-owned configuration files installed with mode 0644, and `seed/etc/` for a starting file the user edits afterwards: it is created only when missing and never compared or replaced. Do not put credentials here.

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

Optional fields include `core` (packages the module can't do without: if one isn't installable on a machine, the module isn't offered there; an option's own packages work the same way), `services`, `user_services`, `groups`, `reload` (units restarted after their `/etc` files change), `variants`, `arch` (CPU types, e.g. `["x86_64"]`), `backends` (e.g. `["apt"]`), `initramfs`, `values` (the generated Lua table under .config that holds the module's options and include settings), `[settings.<name>]`, `[package_names.<distro or backend>]` and `[extra.pacman] aur = [...]`. An executable file under `system/` is installed with mode 0755. Feature sections can use `modules` for optional dependencies.

A setting has a `default` and a `delivery`. With `include`, the config file stays a symlink and reads the value from the generated values file (`require("dotfiles_options").monitors` in Lua). With `merge`, for formats that can't include another file (INI-style files such as systemd units or GTK's `settings.ini`), the installer writes a real copy of the module's `file` with `key` (`Section.Key`) set, and `--diff`/`--health` compare against that copy. See [Values and settings](#values-and-settings) for how values stack. A variant only sets values and packages: `variants/laptop/variant.toml` holds `packages`, `dependencies` and a `[settings]` table, never files. The menu discovers modules automatically. Update profile TOML files to preselect a module.

## Tests

```bash
python3 -B -m unittest discover -s tests -v
```

Tests use temporary home directories, real Stow and, if installed, Hyprland's config verifier. They never install packages or activate system services. Heavier layers run in throwaway containers or VMs:

```bash
docker run --rm -v "$PWD:/src:ro" debian:stable /src/tests/ci.sh          # suite + every profile's dry run
docker run --rm -v "$PWD:/src:ro" archlinux:latest /src/tests/initramfs.sh  # build a real image with the RGB hook
```

### VM lab

`tests/lab` tests the working tree, uncommitted and untracked (not ignored) files included, in disposable KVM guests. Nothing is pushed or deployed, and nothing touches the host's configuration.

```bash
./tests/lab                          # every scenario on every distribution
./tests/lab install                  # one scenario everywhere
./tests/lab -d arch                  # every scenario on one distribution
./tests/lab desktop -d arch          # one scenario on one distribution
./tests/lab boot -d fedora --debug   # then a shell in the guest and a private VNC console
```

That's the whole interface: an optional scenario, `-d`/`--distro` (`arch`, `debian`, `fedora`) and `--debug`, which needs a distribution and a terminal. Images, snapshots, ports, parallelism and cleanup are automatic.

| Scenario | What it proves |
| --- | --- |
| `install` | every profile's dry run and diff, a real install of the Pi profile (`DOTFILES_HOST=vm`), reboot, services, `--sync` repairing a removed link, a repeat install that changes nothing, `--health` |
| `sync` | `--sync` repairing removed links for the generic and Pi profiles; auto-sync against a bare Git remote inside the guest with throwaway keys: unsigned and unknown-key commits refused, a dirty checkout or an edited generated file blocks the update, the interrupted sync is retried after the edit is undone, pending package work is reported, local unpushed work is never overwritten |
| `recovery` | a personal edit to a managed file: `--diff` shows it, `--sync` refuses to overwrite it, the interactive diff replaces it with a backup, `--restore` puts it back and refuses to clobber a newer edit, `--remove` detaches one module and keeps the others |
| `desktop` | desktop vs laptop configuration (GPU widget, battery, hardware file), then a real Hyprland session on the virtual display: config errors, monitors, Waybar, GTK and Qt themes, PipeWire, portals, a notification, a Kitty window, graphical health checks and a screenshot |
| `boot` | builds a real initramfs with the OpenRGB hook in the guest, then boots that kernel and image in a second, diskless QEMU: the CPU's SMBus driver and `i2c_dev` must be live before OpenRGB starts, and OpenRGB must load a synthetic profile (its fake debug motherboard, never your own) |

Coverage by distribution:

| | Arch | Debian 13 | Fedora 45 |
| --- | --- | --- | --- |
| install, sync, recovery | full | full | full |
| desktop | full | configuration only: Hyprland isn't in the installer's package index, the session part is skipped | configuration only, same reason |
| boot | mkinitcpio, full | initramfs-tools image built and its no-OpenRGB fallback checked; RGB skipped (no OpenRGB package) | dracut, full (OpenRGB 1.0rc2, binary `.orp` profile) |

**Results.** Each run prints a table and writes `~/.cache/dotfiles-vm/reports/<time>/result.json`. Under each distribution and scenario sits `run.log` (every host and guest command), `console.log` (serial), `journal.log`, `installer.log`, `health.json`, and when they apply `desktop.png` and `desktop-debug.txt`. `PASS` means every assertion held. `SKIP` names what this distribution can't do, which is a limitation, not a failure. `FAIL` gives the reason and the log to open. The exit code is 0 when nothing failed, 1 otherwise, 130 when cancelled (Ctrl-C stops every guest and its nested QEMU).

**How it works.** Cloud images are pinned to dated releases and their SHA-256, cached in `~/.cache/dotfiles-vm` (`VM_CACHE` overrides). Each distribution gets one provisioned baseline (cloud-init, a throwaway SSH key, the tools, the frozen tree), and every scenario runs on its own copy-on-write snapshot of it, so scenarios never see each other's changes. SSH forwards to a free localhost port, guests have no shared folders, and the host's SSH agent and config are never used. Guests are marked with a lab-only serial number: scenario code refuses to run anywhere else. Distributions run in parallel as far as CPU and memory allow. Everything temporary is removed at the end, even on failure or Ctrl-C, except the reports.

**Debugging.** With `--debug`, after the scenario (pass or fail) you get an SSH shell in the guest, and the run prints the guest's private VNC socket (`unix:/tmp/lab-…/display`, for example `vncviewer /tmp/lab-…/display`) to watch the desktop. Leaving the shell discards the guest.

Host needs: `/dev/kvm`, `qemu-system-x86_64`, `qemu-img`, `cloud-localds` (cloud-image-utils), `ssh`, `ssh-keygen`, `curl`, `git`, and `cpio` for `boot`. A full run takes about 15 minutes and 4.5 GB of RAM per parallel guest. The same lab runs manually on GitHub Actions (`VM lab` workflow, one job per distribution, reports kept as artifacts).


### Nested features and Waybar

Declare a parent before its children. For example, `[options."network.menu"]` belongs to `[options.network]`. A disabled parent hides its children and excludes their packages and modules from the plan. Toggling it back restores their choices in the same session. Use `variants = ["laptop"]` to restrict an option and its descendants.

Waybar reads the generated `~/.config/waybar/layout.jsonc` alongside static widget definitions. Define widgets in display order with `widget` and `position` in `modules/waybar/module.toml`. Child actions merge their `config` into the widget when enabled and `disabled_config` when disabled. This lets the scroll option override Waybar's built-in volume controls. Preview with `./install.sh waybar -i --variant desktop --dry-run`.
