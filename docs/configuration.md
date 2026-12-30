# Configuration

What decides a machine's setup, from the repo down to the machine itself. Every module's options and settings are listed in [modules.md](modules.md).

```text
modules/*/module.toml   what can be installed, with default values
variants                desktop, laptop, generic, server: device type and hardware defaults
profiles/<name>.toml    one machine's variant, modules and values
~/.config/dotfiles/     what only this machine decides (never in the repo)
```

## Variants

A variant is the device type: `desktop`, `laptop`, `generic` (another graphical machine) or `server` (headless). It decides which modules and options are offered (a module's `variants` list) and adds hardware defaults in a module's `variants/<variant>/` folder (see [Writing a module](#writing-a-module)). The list of variants is fixed in the installer.

## Profiles

A profile names a variant, the modules to preselect and that machine's setting values. Several profiles can share a variant. `profiles/` holds one profile per upstream machine; copy the closest one to start your own ([forking.md](forking.md#3-create-your-profile)).

```toml
variant = "generic"
modules = ["bash", "git", "nvim", "hyprland", "waybar", "autosync"]

[settings.hyprland]
monitors = [
    { output = "desc:Vendor Model Serial", mode = "2560x1440@144", position = "0x0", scale = 1 },
]
```

`modules` lists only what you pick directly; dependencies are resolved on every run. Option choices aren't part of a profile: the machine keeps the ones from its last menu.

## Settings

A module declares each value a machine may change, with a default and a delivery:

```toml
[settings.monitors]
default = [{ output = "", mode = "preferred", position = "auto", scale = 1 }]
delivery = "include"
```

The value a machine gets stacks in three layers; the last one that sets it wins:

```text
module default ──▶ variant.toml [settings] ──▶ profile [settings.<module>]
```

So Hyprland uses each display's preferred mode everywhere, laptops turn on `brightness_keys`, and one desktop profile lists its exact monitors. Only declared settings are accepted, with the same type as the default, so a typo fails instead of being ignored.

| Delivery | How the value reaches the app |
| --- | --- |
| `include` | The config file stays a symlink and reads the value from the module's generated `values` file, e.g. `require("dotfiles_options").monitors` in Lua. |
| `merge` | For formats that can't include another file (systemd units, INI files): the installer writes a real copy of the module's `file` with `key` (`Section.Key`) set and stops Stow from linking it. `--diff` and `--health` compare against that copy. |

There is no templating and there are no `.local` override files: a config file is either linked as is or generated from declared values.

## Which profile a machine gets

```text
--profile or --variant ──▶ the saved choice ──▶ menu, nothing preselected
```

You always choose. On a machine's first run the menu lists every profile (with its variant) and every variant, and none is preselected or suggested: the installer never guesses from the hostname, the hardware or the CPU. Picking a profile applies its declared variant and module list. Picking a variant starts from an empty module list. With module names on the command line, the menu asks only for the variant.

After that the choice is saved: the profile in `~/.config/dotfiles/config.toml`, the variant and modules in the saved selection. Later runs reuse it without asking, and `--profile NAME` or `--variant NAME` changes it. A commit can never change which profile a machine uses. If a saved profile is later deleted from the repository, its variant and module choices keep working, and modules deleted from the repository quietly drop out of the saved selection, without uninstalling anything.

## Machine config

`~/.config/dotfiles/config.toml` is written on every successful run, with anything missing filled in. Edit it whenever you like; unknown keys or wrong types fail loudly.

```toml
profile = "my-machine"

[autosync]
enabled = true     # false pauses auto-sync here
remote = "origin"  # remote to pull from
branch = "stable"  # branch this machine follows
notify = ""        # optional ntfy topic URL
```

`remote` and `branch` default to the checkout's upstream on the first run, and to `origin` and `stable` for a checkout that tracks nothing ([autosync.md](autosync.md#stable-and-main)). The file is outside the repo so that a pushed commit can't switch a machine's profile or point it at another remote. Its neighbour `allowed_signers` is explained in [autosync.md](autosync.md).

## Writing a module

A module is a folder under `modules/` with a `module.toml`:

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

| Folder | Installed as |
| --- | --- |
| `home/` | Stow links into your home |
| `system/etc/` | root-owned copies, mode 0644 (0755 if executable) |
| `seed/etc/` | a starting file created only when missing, never compared or replaced |
| `variants/<v>/variant.toml` | that variant's additions: any list key below except `variants`, `arch` and `backends`, plus `[package_names]`, `[extra]` and `[settings]` |
| `variants/<v>/home/`, `system/`, `seed/` | extra files for that variant, installed like the module's own (prefer a setting; only `hibernate` uses this, for the laptop's `/etc` files) |

Never put credentials in a module.

| Key | Meaning |
| --- | --- |
| `name`, `category` | Menu label and section (Shell, Desktop, Appearance, Development, System) |
| `packages` | Upstream package names |
| `core` | Packages it can't do without: if one isn't installable here, the module isn't offered. An option's packages all count as core for that option. |
| `dependencies` | Other modules it needs |
| `variants`, `arch`, `backends` | Where it's offered: variants, CPU types as `uname -m` prints them, package managers (`pacman`, `apt`, `dnf`) |
| `services`, `user_services` | Units enabled after install |
| `groups` | Groups the user joins |
| `reload` | Units restarted when their `/etc` files change |
| `initramfs` | `true` if system file changes need an initramfs rebuild |
| `values` | Path under your home of the generated file holding option choices and `include` settings: a Lua table, or JSON when the path ends in `.json` |
| `layout` | Path of the generated Waybar layout (Waybar only, see below) |
| `gsettings` | `[gsettings.<schema>]` tables of desktop settings applied with `gsettings` |
| `instead_of` | Modules this one stands in for where they can't be installed (Sway for Hyprland) |
| `devices` | Device paths that must exist, e.g. `/dev/kvm` |
| `opt_in` | `true`: never ticked by default, by a section or by select-all |
| `[settings.<name>]` | A setting (see above) |
| `[package_names.<distro or backend>]` | Names that differ there; `false` means not packaged |
| `[extra.pacman] aur = [...]` | AUR packages |
| `[options.<name>]` | An option: `name`, `packages`, `modules`, `default` (true unless set), `variants`, `arch`, `backends` |

Declare a parent option before its children: `[options."network.menu"]` belongs to `[options.network]`. Unticking a parent hides its children and drops their packages and modules.

Waybar widgets are options with `widget` and `position`, in display order; the installer writes `~/.config/waybar/layout.jsonc`. An option's `config` merges into its widget when ticked and `disabled_config` when not.

After adding a module, regenerate the reference with `python3 -IB installer/module_docs.py`, and add it to profiles that should preselect it.
