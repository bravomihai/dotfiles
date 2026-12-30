# Install

How to run the installer and look after a machine afterwards. Profiles, variants and settings are explained in [configuration.md](configuration.md).

## Before the first run

Start from an installed system with networking, a regular user and sudo. Install Git and Python 3.11+ with your package manager and clone into `~/dotfiles`: the auto-sync units expect that path. For auto-sync, [list the public keys you trust](autosync.md#trust). Until you add one, the timer runs and each update attempt fails.

`./install.sh` installs nothing itself. Without Python 3.11+ it prints the install command for your distro and stops. Run it as your regular user from a checkout you trust, and read system files and package recipes before you approve them.

## Run it

| Command | Does |
| --- | --- |
| `./install.sh` | Pick a profile or a variant (first run only, nothing preselected), adjust modules in the menu, review the plan, apply |
| `./install.sh --dry-run` | The same, ending at the plan |
| `./install.sh --list` | List modules |
| `./install.sh --profile <profile>` | Start from a named profile (it also sets the variant) |
| `./install.sh --profile <profile> docker` | A profile with Docker selected on top |
| `./install.sh --variant generic nvim` | One module with its default options, no profile |
| `./install.sh nvim` | The same with the saved variant; on a first run the menu asks for one |
| `./install.sh nvim -i` | Choose that module's options first |
| `./install.sh kitty bash git` | Several modules |
| `./install.sh hyprland --variant laptop -i` | A module with another variant's hardware settings |
| `./install.sh --profile <profile> --configs-only` | User files only: no packages, no system changes (Stow must be installed) |

A profile dry run uses the profile's defaults unless you add `-i`. Named modules use their default options and the variant you saved; on a first run without `--variant` the menu asks for one. Modules a machine can't run (wrong variant, CPU or package manager, or a required package this distro doesn't have) drop out of a profile with a "Not available here" note; a module tied to another package manager (such as `unattended-upgrades` off apt) drops out silently, and a module you name explicitly fails instead.

## Packages

The package manager comes from `/etc/os-release`: pacman (Arch and derivatives), apt (Debian, Ubuntu), dnf (Fedora, RHEL); anything else gets user files only. Modules use upstream package names and map the exceptions per distro. A package your distro doesn't have is listed as not packaged here and never aborts the run. Stow is added automatically when a module links files.

On pacman, installs use `pacman -Syu --needed`, so a run can upgrade the system. For AUR packages the installer adds Git and base-devel, and if yay is missing it clones yay-bin into a temporary directory, shows you the recipe and asks before running `makepkg -si`. The `yay` module builds yay-bin even when nothing needs the AUR, and is skipped when any yay is already on `PATH`.

Nothing is ever uninstalled. Personal apps (browsers, password managers, chat clients) are yours to install; the installer only installs what modules need.

## The menu

You pick a profile, then edit modules and their options in one tree. Sections (Shell, Desktop, Appearance, Development, System) and modules start closed. Open a module to see its options and its packages, each marked `new`, `installed` or `not packaged here` under the name this distro uses; `git (3)` means three offered modules need it. A menu for named modules (`./install.sh nvim -i`) skips the sections.

| Key | Action |
| --- | --- |
| ↑/↓ or j/k | Move |
| → or l / ← or h | Open a branch or go to its first child / close it or go to its parent |
| t | Toggle the current branch open or closed |
| Space | Tick a module, option or whole section |
| a / n | All / none, among modules or among sibling options |
| Home, End, Page Up, Page Down | Move faster |
| Esc / q | Back to profile selection / quit |

`[x]` is your choice, `[+]` (red) a dependency something else pulled in, `[ ]` unticked; an arrow names what requested it. Dependencies are read-only: untick what requested them to release them. Choices are kept per profile while the menu is open. Set `NO_COLOR=1` for no colors. Piped input and dumb terminals get numbered prompts instead.

After Enter you get one plan. Press y to apply or Esc to edit again.

## What a run looks like

Every question comes first: the sudo password (once, before the menu), then the plan, then the yay-bin recipe if needed. After that each step is one line with a spinner or bar:

```text
Packages (apt): 26 new, 2 not packaged here
 ✓ Packages          26/26
 ✓ User files            9/9
 ⠹ System services   docker
```

The package count covers the plan's packages, not their dependencies, so it may pause and then jump. When the plan lists `Groups`, log out and back in afterwards.

On a bare text console the installer lowers the kernel log level to emergencies for the run (`dmesg -n 1`) and restores it afterwards, even after Ctrl+C; the messages still reach `journalctl -k`.

## Logs

Each applying run writes `$XDG_STATE_HOME/dotfiles/logs/install-<time>.log` (default `~/.local/state`); `latest.log` points at the newest, and the last 20 are kept. A log holds the command, the full plan, and every command each step ran with its output and exit code. A failed step shows its last 20 lines and the log path.

```bash
less ~/.local/state/dotfiles/logs/latest.log
```

## Sync after pulling

```bash
./install.sh --sync --dry-run
./install.sh --sync
./install.sh --sync waybar
```

Sync works from the saved selection (`$XDG_STATE_HOME/dotfiles/selection.json`). It regenerates option and setting files and repairs missing or changed links in your home, asking before it replaces a file you edited (with a backup). It never installs packages, touches `/etc`, enables services or reloads apps. Afterwards it verifies your files and reports missing packages, differing system files, inactive units and missing groups; run `./install.sh` to apply those. A named sync touches only those modules.

`./install.sh --sync --json` prints one JSON report on stdout (progress on stderr) and refuses conflicting edits instead of asking. Its `status` is `preview` (with `--dry-run`), `ok`, or `pending` with the outstanding work grouped by package, file, service and group; all three exit 0. A conflict or failed verification exits nonzero. [Auto-sync](autosync.md) uses this mode.

## Health

`./install.sh --health` diagnoses the running setup without changing anything: packages, links, generated files, system files, failed units, timers and groups, plus module checks (Hyprland config errors and monitors, Waybar, audio and portals from a Hyprland terminal; Neovim's `vim.pack`; early RGB's initramfs and boot journal; auto-sync's signatures and retries).

| Command | Checks |
| --- | --- |
| `./install.sh --health` | The last applied selection; skipped on a machine with none |
| `./install.sh --health --profile <profile>` | A profile's defaults |
| `./install.sh --health nvim` | One module (with the saved variant, else add `--variant`) |
| `./install.sh --health waybar --variant laptop` | One module for a variant |
| `./install.sh --health --json` | Any of the above as JSON |

Each check has `id`, `status` (`ok`, `warn`, `skip`, `fail`), `message` and an optional `fix`. `skip` means the check couldn't run here, not that it failed. Exit 0 without failures, 1 with any, 2 for bad arguments.

## Drift, undo and new config

| Command | Does |
| --- | --- |
| `./install.sh --diff --dry-run` | Exit 1 if anything drifted |
| `./install.sh --diff` | Diff per drifted link, generated file and `/etc` file; in a terminal choose keep repo, keep local (copied into the module) or skip |
| `./install.sh --restore --list` | Earlier runs, newest last |
| `./install.sh --restore [RUN]` | Undo a run's home changes (default: the latest); add `--dry-run` to preview |
| `./install.sh --remove kitty` | Detach a module's links after asking; keeps packages, system files and your edits |
| `./install.sh --unmanaged` | Config in `~` and `~/.config` no module owns and `ignore.toml` doesn't exclude |
| `./install.sh --adopt .config/foot` | Copy it into a new `modules/foot` and link it back; never commits, refuses files that look secret or hold a line like `password = …` |

Every run that changes home files keeps a backup in `$XDG_STATE_HOME/dotfiles/backups/install-<time>-*/` with a `manifest.json`. Restore removes what that run created and puts back what it replaced; files edited since are kept and reported, and the saved selection stays. It also undoes a run that was killed halfway. Only one run at a time may change things; a second one stops and says so. Replaced `/etc` files are copied to `/var/backups-dotfiles.*`. Package installs and system changes are not transactional.

## Neovim version

The full Neovim config (desktop, laptop and generic variants) loads its plugins with `vim.pack`, which needs Neovim 0.12 or newer. The installer only installs your distro's package and doesn't manage versions, so on a distro that ships an older Neovim (Debian 13 has 0.10), install a newer one yourself; `./install.sh --health nvim` tells you whether yours is new enough. The server variant's config is minimal (editor settings only, no plugins or theme) and works on older versions.

## Hardware notes

**Laptops.** Check the hardware before the first run (`lspci -nnk | grep -EA3 'VGA|3D|Display'`, `ls /sys/class/backlight`), and after starting the desktop check `hyprctl monitors`, `brightnessctl --list` and `./install.sh --health`. The installer doesn't configure GPU drivers, networking or a login manager.

**Docker.** The upstream desktop and laptop profiles include Docker and Compose; the server profile leaves it optional. The module enables Docker and adds you to the docker group. Log out and back in afterwards. Removing a module from the repository leaves installed packages, services and system files alone.

**Early RGB.** The `openrgb` module (desktop, x86_64) installs a unit and hooks for whichever initramfs tool is present (mkinitcpio, dracut or initramfs-tools). The hooks pick the SMBus driver from the CPU vendor and find the right Qt plugin. When those files change, the plan shows the initramfs rebuild and runs it after you confirm. Activation stays yours:

- mkinitcpio: point a preset's `default_config` at `/etc/mkinitcpio-openrgb.conf`; keep the fallback image without the hook.
- mkinitcpio or dracut: add `rd.systemd.wants=openrgb-early.service` to the kernel command line.
- initramfs-tools: add `openrgb.early` to the kernel command line.

The early service loads the profile `early-rgb`. A fresh install creates an empty one (no LEDs set) and never touches it again. To set your boot colors run `sudo openrgb --config /etc/openrgb`, save the profile as `early-rgb`, then rebuild the initramfs. OpenRGB 1.0+ saves `profiles/early-rgb.json`; 0.9 and the 1.0 release candidates save `early-rgb.orp` and ignore the empty JSON, so there early RGB does nothing until you save once. Keep `/etc/openrgb/` in a private backup.

`openrgb-late.service` loads the same profile again after boot. OpenRGB looks for USB devices only once, and some motherboard controllers appear after the early run has started; without the second run they stay dark while the RAM lights up. It also runs after waking from hibernation, because a controller that lost standby power forgets its colors; the lights come back 10 to 15 seconds after the session.

## Clipboard history

Hyprland and Sway record what you copy with `cliphist` (their "Clipboard history" option, on by default). Super+V opens the last 750 entries in a small GTK list (`cliphist-menu`), because Rofi gives every row the same height. Pictures appear as miniatures; type "image" to list only those. A click or Enter pastes the entry into the window you were typing in (Ctrl+V, or Ctrl+Shift+V in a terminal) and leaves it on the clipboard. Esc, Super+V or a click next to the list closes it. The terminals it knows are listed in `~/.local/bin/cliphist-pick`.

The history is an unencrypted file, `~/.cache/cliphist/db`. Password managers can mark a copy as sensitive, and cliphist skips those. Not every program does, browser extensions in particular, so a password copied from one can stay in the history. `cliphist wipe` empties it.

## Sway

Where Hyprland can't be installed (Debian and Fedora ship no package), a profile that asks for Hyprland gets the `sway` module instead, because Sway declares `instead_of = ["hyprland"]`. Where Hyprland exists it stays the default, and Sway is just another module you can tick.

Start it from a text console with `sway-session` (in `~/.local/bin`), not plain `sway`. It sets the Wayland session variables and loads `~/.config/environment.d`, where the Qt module keeps its theme setting.

- **Keys.** The same as the Hyprland module wherever Sway has the same idea: Super+Q terminal, Super+R or Super+Space launcher, Super+C close, Super+Shift+V float, Super+arrows focus, Super+Shift+arrows move, Super+1…0 workspaces, Super+Shift+S area screenshot, Print full screenshot, Super+V clipboard history, Super+Shift+E emoji. Super+S shows the scratchpad (Hyprland's special workspace), and Super+Shift+minus sends a window there. Super+M asks before leaving Sway, and Super+Shift+R reloads the config.
- **Displays.** Sway has its own `monitors` setting, with the same shape as Hyprland's. Set it under `[settings.sway]` in a profile. `output = "desc:Make Model Serial"` matches one display, and `output = ""` matches all of them.
- **How the values arrive.** Sway's config has no conditions. The installer writes the menu choices and settings to `~/.config/sway/dotfiles_options.json`, and `~/.config/sway/options.py` applies them through `swaymsg` (displays and optional bindings on every reload, plus the programs that start once per session).
- **Bar and portals.** Waybar lists both compositors' workspace and window widgets and drops the pair whose compositor isn't running. Sway starts `sway-session.target`, which activates `graphical-session.target`. Without that, portals won't start on newer systems.
- **Health.** `./install.sh --health` from a Sway terminal checks Sway's socket, its outputs against your `monitors`, the wlroots portal, PipeWire and Waybar.
