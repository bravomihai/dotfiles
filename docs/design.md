# Design

Why the installer works the way it does: the architecture and every decision taken. How to use it lives in the other [docs](../README.md#docs).

Status: **implemented** (build order steps 1–10), pending review. It describes where `install.sh` and `installer/` went: **one repo that installs on any Linux distro**, for a desktop, a laptop and a headless Raspberry Pi 5. "Where we are today" below describes the code *before* this work. Decisions taken on open questions during implementation are listed in [Resolved during implementation](#resolved-during-implementation).

**Ground rule: distro-neutral by default.** The core (`catalog`, `resolve`, `apply`, modes, profiles) never names a distro or package manager. Everything distro-specific lives in exactly two places: package backends (§2) and initramfs adapters (§11). Arch is just one backend among `apt`, `dnf` and `pacman`, not the reference. The only Arch-specific text below describes the code as it is today.

Each section has the same shape: **What**, **Why**, **Decisions**, **Open questions**.

## Where we are today

```mermaid
flowchart LR
    sh["install.sh<br/>pacman bootstrap of python"] --> main["main.py<br/>argparse, configure"]
    main --> cat["catalog.py<br/>catalog, read, resolve → Plan"]
    main --> boot["bootstrap.py<br/>packages, install: pacman/yay"]
    main --> app["apply.py<br/>deploy_home via stow,<br/>deploy_system, detach"]
    main --> pref["preferences.py<br/>gsettings"]
    cat --> mods[("modules/*/module.toml<br/>home/ system/etc/ variants/")]
    main --> prof[("profiles/*.toml")]
    app --> state[("~/.local/state/dotfiles<br/>selection.json, backups/install-*")]
```

| Piece | Current behaviour | Limitation this doc addresses |
| --- | --- | --- |
| Variants | `desktop`, `laptop`, `generic`, hardcoded twice in `main.py` (`--variant` choices and the `if variant not in (...)` check in `configure`) | No `server`, no CPU arch awareness |
| Packages | `install.sh` bootstraps with `pacman`; `configure` calls `pacman -Qq`; `bootstrap.install` runs `pacman -Syu` / `yay -S` | Arch only |
| Profile choice | `--profile`, else menu with the last profile preselected | No per-host config, no auto-detect |
| Home deploy | `deploy_home` backs up conflicts to `backups/install-*` and tracks them in the local `saved` dict, rolls back on failure | No way to undo a successful run |
| Drift | `--diff --dry-run` exits 1 for pending changes | Use `--diff` in a terminal to resolve file differences |
| Secrets | README says keep identity in `~/.gitconfig.local` by hand | Replaced: §8 has no secrets mechanism and no local override files |
| OpenRGB | `modules/openrgb` ships an mkinitcpio hook hardcoding `i2c_piix4`; profile lives only in `/etc/openrgb` | AMD + mkinitcpio only, profile not in repo, activation manual |
| Docker | `modules/docker` installs `docker`, `docker-compose` only | Service not enabled, user not in `docker` group |
| Tests | `tests/test_installer.py`, `test_bootstrap.py`, `test_menu.py` (pytest, ~60 tests) | Not run in CI, no distro/VM coverage |

## Target picture

```mermaid
flowchart TD
    tStart(["install.sh"]) --> tHost{"profile?"}
    tHost -->|"--profile"| tP
    tHost -->|"--variant"| tP
    tHost -->|"saved choice"| tP
    tHost -->|"ask, nothing preselected"| tP
    tP["profile: variant, modules, setting values"] --> tFilter["filter modules by<br/>variant and arch"]
    tFilter --> tDistro["detect distro<br/>/etc/os-release"]
    tDistro --> tBackend["package backend<br/>pacman+yay · dnf · apt · configs-only"]
    tBackend --> tPlan["resolve → Plan"]
    tPlan --> tRun{"mode"}
    tRun --> tApply["apply"]
    tRun --> tCheck["--health / --diff"]
    tRun --> tRestore["--restore"]
    tRun --> tUnmanaged["--unmanaged / --adopt"]
    tRun --> tSync["--sync, also from systemd timer"]
```

---

## 1. CPU architecture gating and the `server` variant

**What.** (CPU architecture, not Arch Linux.) Modules may declare `arch = ["x86_64"]` or `["aarch64"]` in `module.toml`. The installer asks the machine for its CPU type (Python's `platform.machine()`, same answer as `uname -m`). If that value isn't in the module's `arch` list, the module is hidden from the menu and rejected by `resolve`, the same way `variants` works now. Example: `cuda` with `arch = ["x86_64"]` disappears on the Pi, because the Pi answers `aarch64`. Add a fourth variant, `server`, meaning headless.

**Why.** `cuda`, `openrgb` and the desktop modules are meaningless (or uninstallable) on a Pi. Today nothing stops you selecting them.

**Decisions.**
- `arch` is a new key in `catalog.LISTS`, validated like `variants`, checked in `resolve.visit` next to the variant check, and also on options (`options_for`).
- Missing `arch` means "any".
- Variants move out of `main.py` into one constant (e.g. `catalog.VARIANTS`) so `argparse` and `configure` use the same list instead of two hardcoded copies.
- `server` excludes every GUI/hardware module by *not* listing it in their `variants`; modules don't need a "not server" flag.

**Open questions.**
- Should variants become data (derived from `profiles/*.toml`) instead of a constant?
- Do we need `armv7l` at all, or is the Pi strictly 64-bit?

## 2. Distro-agnostic package backends

**What.** Detect the distro with `platform.freedesktop_os_release()`: match `ID` first, then each entry of `ID_LIKE`. Pick a backend:

| Backend | Matches | Install | Query installed | Extra sources |
| --- | --- | --- | --- | --- |
| `apt` | `debian`, `ubuntu`, `raspbian` | `apt-get install` | `dpkg-query -W -f '${db:Status-Abbrev} ${Package}\n'`, keep `ii` lines | none |
| `dnf` | `fedora`, `rhel` | `dnf install -y` | `rpm -qa --qf '%{NAME}\n'` | COPR, later maybe |
| `pacman` | `arch`, `ID_LIKE=arch` | `pacman -Syu --needed` | `pacman -Qq` | AUR via `yay` (today's `bootstrap.install_yay`) |
| `configs-only` | anything else | – | – | – |

`packages` holds the common upstream name, not any one distro's spelling. Modules add per-distro maps only where a distro differs:

```toml
packages = ["fd", "ripgrep", "neovim"]

[package_names.fedora]
fd = "fd-find"

[package_names.debian]
fd = "fd-find"
```

**Why.** The Pi will likely run Debian / Raspberry Pi OS, and the server variant should work on any headless distro.

**Decisions.**
- A package with no mapping and no availability on the target distro → **warn and skip**, never abort the whole run. The summary lists skipped packages.
- Backend-only sources move under the backend: today's top-level `aur = [...]` becomes `[extra.pacman] aur = [...]`, and the same shape later fits COPR or a PPA. Other backends report those packages as skipped.
- Every backend is a peer implementing the same small interface (`detect`, `installed`, `install`, `name_for`). No backend is the default; with no match you get `configs-only`.
- `install.sh` stops calling `pacman` directly: it only checks for `python3 >= 3.11` and prints the right install hint per distro.
- `bootstrap.py` becomes the backend module (`bootstrap.packages` / `bootstrap.install` dispatch on the backend); `main.configure` stops calling `pacman -Qq` itself.
- Unknown distro falls back to `configs-only` automatically.

**Open questions.**
- Map keyed by `ID` (`debian`) or by backend (`apt`)? Ubuntu vs Debian names rarely differ, so backend-level might be enough with `ID` overrides.
- Does Debian stable's Python (3.11 on bookworm) stay good enough, or do we pin a floor in `install.sh`?
- Should `apt` runs do `apt-get update` first every time?

## 3. Server variant modules

The upstream server profile installs Bash, Git, minimal Neovim, journald limits and auto-sync. It selects automatic updates where apt or dnf supports them. Neovim starts without plugins or development tools on servers.

Docker and Compose are included in the upstream desktop and laptop profiles. The Docker module remains independently selectable. The installer only enables requested services and adds group memberships. It leaves existing system configuration, services and packages in place when a module is retired.

## 4. `--unmanaged` and `--adopt`

**What.** `--unmanaged` scans `~/.config` (and top-level dotfiles in `~`) for entries that are not links into this checkout and not ignored, and lists them. `--adopt <name>` moves one into a new `modules/<name>/home/...`, writes a minimal `module.toml`, and links it back via the normal `deploy_home` path.

**Why.** Config created by apps since the last time you looked never ends up in the repo unless you go hunting.

**Decisions.**
- Ignore list in a new `ignore.toml` at the repo root, glob patterns: caches, browser profiles, Electron app state (`Code/`…), anything with tokens.
- Adopt **must refuse** secrets: ignore-listed paths, files matching secret-ish names (`*token*`, `*credentials*`, `*.key`, `auth*.json`), and files containing obvious key material. It's a hard refusal, not a warning.
- Adopt never commits; you review `git status` yourself.

**Open questions.**
- Scan only `~/.config` or also `~/.local/share` and `~`?
- Should adopt pick a category, or leave `category = "Other"`?

## 5. `--restore`

**What.** `--restore --list` shows previous runs; `--restore [timestamp]` (default: latest) undoes that run's home changes.

**Why.** `deploy_home` already backs up every replaced file into `~/.local/state/dotfiles/backups/install-*`, but the only way back is the manual `cp -a` described in the README "Recovery" section.

**Decisions.**
- Persist the in-memory `saved` mapping from `deploy_home` as a manifest inside each backup dir (e.g. `manifest.json`: rel path → backup copy, plus the links/generated files that were created). Restore = remove what that run created, put back what it replaced.
- Name backup dirs with a sortable timestamp instead of only `mkdtemp`'s random suffix.
- Backups stay in `$XDG_STATE_HOME/dotfiles/backups` (default `~/.local/state`), never inside the repo: a `git clean -fdx` or a fresh clone would wipe them right when you need them. Today `apply.backup_dir` and `main.remember` hardcode `.local/state`; both should read `$XDG_STATE_HOME` first.
- User files only. Packages and `/etc` (backed up to `/var/backups-dotfiles.*` by `deploy_system`) are out of scope.
- Refuse to overwrite a file that changed after the run; report it instead.

**Open questions.**
- Should restore also roll back `selection.json` to its pre-run state?
- Prune old backups (keep last N)?

## 6. Profile resolution

**What.** Order of precedence:

```mermaid
flowchart LR
    A["--profile or --variant"] -->|"else"| M["saved choice<br/>config.toml profile, selection.json variant"]
    M -->|"else"| D["ask: every profile and variant, none preselected"]
```

Profiles are machines, named after their hostnames; variants are device types. A profile declares its variant.

**Machine config.** `~/.config/dotfiles/` holds the two things only the machine decides, both generated, so nothing has to exist before the first run:

| File | Holds | Why it is not in the repo |
| --- | --- | --- |
| `config.toml` | `profile`; `[autosync] enabled, remote, branch, notify` | a pushed commit must not change a machine's profile or point it at another remote |
| `allowed_signers` | the key(s) auto-sync trusts | a commit must not be able to vouch for itself |

Every successful run writes `config.toml` (atomically, only when it changed); unknown keys or wrong types fail loudly. `--profile` updates it.

**Forks.** Clone → copy the closest profile to `profiles/<hostname>.toml` → `./install.sh --profile <hostname>` → signed commit. Upstream changes come in with a local `git merge -S upstream/main` (GitHub's Sync fork button makes an unsigned merge that auto-sync rejects); a forker's commits come back with `git cherry-pick -S`.

**Decisions.**
- Nothing chooses for the user: no hostname mapping, no hardware, chassis or CPU guess, no preselection or suggestion. Hardware is only read for compatibility (a module's CPU, devices and package manager).
- The first choice is saved (`config.toml`, `selection.json`) and reused; a profile deleted later keeps its saved variant and modules working. Per-machine values live in the profile's `[settings.<module>]` (see the Settings and values decision).

## 7. `--diff`

**What.** For each drifted item show what changed, then ask: keep repo or keep local.

| Drift | Shown as | Keep repo | Keep local |
| --- | --- | --- | --- |
| Link replaced by a real file | unified diff file vs repo source | back up + relink | copy file into the module, relink |
| `/etc` file differs (`system_changes`) | unified diff | reinstall from repo | copy into `system/` (sudo read) |
| Missing link | listed | relink | detach from selection |
| Missing package | listed | install | – (report only) |
| Generated option file differs | unified diff | regenerate | – |

**Why.** Editing an app's settings UI often replaces the symlink with a real file and you silently lose the link.

**Decisions.**
- `--diff` reuses `changes()` and `system_changes()` for detection; it's a reporting/resolving layer on top, not a second planner.
- Noninteractive `--diff` only prints; resolving needs a terminal.

Use `--diff --dry-run` for read-only inspection. `--sync` verifies the user settings it applies. `--health` diagnoses runtime problems independently.

## 8. Secrets

**What.** No secrets mechanism at all. The repo and the installer hold no secrets and point at no secret files. Git identity and signing live in the user's own `~/.gitconfig`, which no module touches; the Git module ships only shared defaults in `~/.config/git/config`.

**Why.** A secret file the installer knows about is a second, invisible configuration. Forcing a password manager on whoever uses this repo is overkill.

**Decisions.**
- No `.local` override files anywhere (`~/.gitconfig.local`, `~/.config/bash/local.sh` and `local_files` are gone). Per-machine values are profile settings; the machine's own choices are `~/.config/dotfiles/config.toml`.
- The installer writes only two local files of its own, both outside the repo: `config.toml`, and `allowed_signers`, which it only creates with an explanatory comment and never puts a key into.
- `--adopt` (§4) still refuses secret-looking names and everything in `ignore.toml`.

## 9. CI and testing

**What.** Testing in layers, cheapest first:

```mermaid
flowchart LR
    U["unit tests<br/>every push"] --> C["containers<br/>archlinux · fedora · debian<br/>--dry-run per profile"]
    C --> V["tests/lab: KVM guests<br/>local or manual Actions<br/>install · sync · recovery · desktop · boot"]
    V --> R["real box<br/>hardware only"]
```

- GitHub Actions matrix over `archlinux`, `fedora`, `debian` containers, plus `debian` on a native arm64 runner, on every push: the suite (pytest), which includes `./install.sh --profile <p> --dry-run` for every profile against that distro's package index. When all of them pass on `main`, the last job fast-forwards `stable`.
- `tests/lab` ([testing.md](testing.md#vm-lab)): disposable guests from pinned cloud images (KVM for Arch, Debian and Fedora; an emulated `debian-arm64` guest on request), one provisioned baseline per distribution and a snapshot per scenario. `install` (real Pi-profile install, reboot, services, sync repair, health), `sync` (signed auto-sync against a guest-local remote), `recovery` (diff, restore, remove), `desktop` (variants, then a real Hyprland session on Arch, or the Sway session that stands in for it on Debian and Fedora, and a screenshot), `boot` (real initramfs booted disklessly: drivers live before OpenRGB, synthetic profile loaded). Runs locally before anything reaches the desktop, and manually on Actions (`vm.yml`).

**Decisions.**
- Containers can't test systemd or initramfs; that's what the VM layer is for.
- `--dry-run` must not need sudo or a TTY so it runs in CI as-is.

**Decided.**
- arm64: both. A native GitHub arm64 runner runs the container suite on every push; the lab's emulated `debian-arm64` guest covers installs and boots on request.
- The VM lab stays manual on Actions (minutes), and is run locally before deploying.

## 10. Auto-sync by pull

**What.** Every machine pulls; nothing ever pushes into a machine.

```mermaid
sequenceDiagram
    participant T as systemd user timer
    participant R as ~/dotfiles
    participant N as notify
    T->>R: git fetch
    alt behind AND clean tree AND tip signed by a key in the machine's allowed_signers
        R->>R: git merge --ff-only FETCH_HEAD
        R->>R: install.sh --sync --json (apply and verify user settings)
        R->>N: desktop notification / ntfy (config.toml notify)
    else otherwise
        R->>N: report why it skipped
    end
    Note over R,N: system/package changes reported as pending, never auto-sudo
```

| Machine | Trigger |
| --- | --- |
| Desktop, laptop | user timer: on boot, on resume, periodic |
| Pi | daily poll |

**Decisions.**
- Signature check uses `git verify-commit` against `~/.config/dotfiles/allowed_signers`, which the user fills by hand; the installer only creates it with a comment when it is missing. The repository carries no signer list, so no commit, fetched or local, can add a signer. The timer stays active with an empty list. Each attempt fails before fetching, and the installer and `--health` show the path and line format.
- Remote, branch and on/off come from `config.toml`; a checkout on another branch is skipped with a notification.
- Dirty tree or diverged branch → skip and notify, never stash or reset.
- Sync checks packages, `/etc`, services and groups without sudo. It returns manual actions as structured data even when the user settings were already current. A failed verification or malformed result keeps the retry marker.

**Open questions.**

## 11. Early RGB in the initramfs

**What.** RGB must be off during the LUKS passphrase prompt, so OpenRGB has to run inside the initramfs. Keep that, make it portable.

| Part | Today (`modules/openrgb`) | Proposed |
| --- | --- | --- |
| Unit | `system/etc/systemd/system/openrgb-early.service` | shared, unchanged idea |
| Profile | only in `/etc/openrgb/` on the desktop, not in repo | shipped in the module, user-editable |
| i2c driver | hardcoded `i2c_piix4` in `mkinitcpio-openrgb.conf` | detected: AMD → `i2c_piix4`, Intel → `i2c_i801` |
| Initramfs tool | mkinitcpio hook only (`initcpio/install/openrgb_early`) | per-tool hooks: mkinitcpio, dracut, initramfs-tools |
| Rebuild | manual (README) | installer rebuilds, or at least prompts to |

**Decisions.**
- OpenRGB "save to device" is **rejected**: unreliable and fails on this hardware.
- The profile ships in the repo; `Configuration.json` / `OpenRGB.json` stay host-local if they contain device serials.
- Chipset detection from `/proc/cpuinfo` vendor or PCI SMBus device, recorded in the plan summary.
- Rebuilding the initramfs is a system change: shown in the plan, confirmed, never done by `--sync`.

**Testing.** Inspect the built image (`lsinitcpio` / `lsinitrd` / `lsinitramfs`) for the binary, Qt offscreen plugin, unit and profile → VM with LUKS → real box, keeping the fallback initramfs as the escape hatch.

**Open questions.**
- Detect the initramfs tool by what's installed, or by distro?
- Can the Qt offscreen plugin path (`/usr/lib/qt6/plugins/platforms/libqoffscreen.so`) be resolved instead of hardcoded?

---

## Suggested build order

| # | Step | Unblocks |
| --- | --- | --- |
| 1 | CI: pytest + `--dry-run` in Debian, Fedora and Arch containers from day one (configs-only until §2 lands) | catches distro assumptions early |
| 2 | Variants as one constant + `server` + CPU arch gating (§1) | Pi |
| 3 | Package backends + name maps (§2); CI dry-runs now include packages | Pi |
| 4 | Profile resolution (§6) | per-machine runs without flags |
| 5 | Server modules (§3) | Pi bring-up |
| 6 | `--restore` (§5) | safer experimentation |
| 7 | `--diff` (§7) | auto-sync confidence |
| 8 | Auto-sync (§10) | hands-off machines |
| 9 | `--unmanaged` / `--adopt` (§4) | repo hygiene |
| 10 | Portable early RGB (§11) + VM CI layer (§9) | the laptop, other PCs |

The Pi is blocked on steps 2 and 3.

## Open questions (summary)

- Variants as data or a constant?
- Package maps keyed by distro `ID` or by backend?
- Initramfs tool detection by installed binary or by distro.

## Resolved during implementation

| Question | Chosen | Why |
| --- | --- | --- |
| Variants as data or constant | constant `catalog.VARIANTS` | one place, validated against manifests |
| Package maps keyed by `ID` or backend | both: `ID`, then `ID_LIKE`, then backend name | Ubuntu inherits Debian maps, per-distro overrides still possible |
| Packages a distro lacks | skipped if absent from the backend's index; `false` in a map marks "not packaged" | index check catches what maps miss |
| Backend-only modules | new `backends = [...]` key (paccache, unattended-upgrades, dnf-automatic) | not in the original design; keeps pacman-only timers off Debian |
| Host files and hardware guesses | removed: the user picks a profile or variant once, and the choice is saved | a guess that preselects still decides for the user |
| Restore and `selection.json` | not rolled back | `--diff --dry-run` after restore shows the difference |
| Initramfs tool detection | by installed binary, mkinitcpio → dracut → initramfs-tools | some distros ship several |
| Qt offscreen plugin path | resolved at build time from the Qt major OpenRGB links against | Fedora's OpenRGB uses Qt5 |
| Auto-sync signer list | `~/.config/dotfiles/allowed_signers`, filled by the user only (the installer creates it with a comment), never read from the repository; the timer runs independently of the signer list | a commit can't add a signer, a machine that never commits needs no signing key, and nothing trusts a key behind the user's back |
| VM lab | `tests/lab [scenario] [-d distro] [--debug]`; five scenarios × Arch, Debian, Fedora (KVM) and an opt-in emulated `debian-arm64`, on pinned, checksum-verified cloud images; one cloud-init baseline per distro and a qcow2 overlay per scenario; frozen working-tree archive over SSH on a dynamic localhost port; JSON results; manual `workflow_dispatch` on Actions | reproducible without pushing; no lifecycle flags because every image, snapshot, port and cleanup decision has one right answer; the guest-only serial keeps scenario code off the workstation |
| arm64 CI | a native arm64 runner for the container suite on every push; an emulated arm64 lab guest, run only with `-d debian-arm64` | the native runner is fast enough for every push; emulation is several times slower, so it stays opt-in |
| Personal apps | no modules for them | too personal for a system installer; the installer installs only what modules need, and personal apps are the user's job (no extra-packages list, no `packages` in profiles) |
| Menu "select all" | lists only modules that fully resolve on this machine, dependencies included | selecting an unavailable module used to abort the run |
| Modules deleted from the repo | dropped from the saved selection silently, nothing uninstalled or disabled | `--sync` and `--health` keep working after a module is removed |
| Install output | short plan and one progress line per step; every command's output and the full plan go to `$XDG_STATE_HOME/dotfiles/logs` (`latest.log`), named at the end; no verbose mode | the package manager's output buried the installer's own messages, and one log file is easier to debug than a terminal |
| Plan display | one count line (`Packages (apt): N new, M not packaged here`); package names are shown under each module in the menu, with the distro's name and status, and `(N)` after a package that N modules need (counted over the modules offered); full lists in the log | a per-module list in the plan didn't fit a 25-line console, and a shared package had to be credited to one module |
| Module menu layout | collapsible sections from `category` (Shell, Desktop, Appearance, Development, System), closed at start; Space on a section toggles all of it; scoped menus (`install.sh nvim -i`) stay flat | 17 "Category / Name" rows didn't fit the console, and most choices are per area anyway |
| Early RGB profile | the service and hooks load `early-rgb`; the module seeds an empty `/etc/openrgb/profiles/early-rgb.json` (`{"profile_name": "early-rgb", "controllers": []}`, loads cleanly in OpenRGB 1.1) only when missing, via a new `seed/` folder that is never diffed | no personal profile name or colours in the repo; the user's own profile survives every run |
| Late RGB run | `openrgb-late.service` applies `early-rgb` again from the booted system; the early unit is unchanged | OpenRGB 1.1 enumerates USB once, and a motherboard controller can appear seconds later; delaying the early unit would push its slow detection past a quickly typed passphrase, which stops it |
| RGB after hibernation | a drop-in for `systemd-hibernate.service` restarts `openrgb-late.service` once the session is back | the restored session still counts the boot run as done; a separate unit in `services` would look inactive to the installer on every run |
| Early RGB profile formats | hooks and the boot health check accept `profiles/early-rgb.json` (OpenRGB ≥ 1.0) or `early-rgb.orp` (1.0 release candidates, 0.9); the VM boot test saves its profile with the packaged OpenRGB against its fake debug motherboard (`DebugDevices` in OpenRGB.json) | Fedora 45 ships 1.0rc2, which only reads `.orp` from the config root and reports success only when a profile entry matched a detected device; an empty profile can't prove a load |
| Appearance split | Hyprland options only start or bind things (`bar` installs and starts Waybar, `notifications` installs Mako); looks are standalone Appearance modules (`gtk`, `qt`, `hypr-look`, `hypr-animations`, `waybar`, `mako`), and `hyprland.lua` loads `appearance`/`animations`/`qt` only if present; selection.json v4 adds those modules to the roots of older selections that had them | each look can be dropped on its own; options can't carry files, so the GTK/Qt dark themes stay two modules; Hyprlock stays a dependency of idle-and-lock because hyprlock without a config has no password field |
| AUR helper | `yay` module (pacman only) is just `[extra.pacman] aur = ["yay-bin"]`, reusing the existing build flow; `bootstrap.packages` drops `yay-bin` when any `yay` is on PATH | no second code path; never replaces a source-built yay |
| Settings and values | `module.toml` declares `[settings.<name>]` with a `default` and a delivery; values stack module default → `variants/<v>/variant.toml` `[settings]` → profile `[settings.<module>]`, last wins, type-checked against the default; `include` adds the value to the module's generated `values` file (the Lua table that already held menu options), `merge` writes a real copy of an INI-style module file with `Section.Key` replaced and keeps stow from linking it; variants carry values instead of files; host `[vars]` removed | one place for per-machine values instead of file copies per variant or profile; no templating engine; menu options stay separate because they also pull packages and modules |
| Unavailable modules | `core` packages per module, all packages per option; checked against the installed set and the package index before the menu | modules a distro can't really run (Hyprland on Debian) were offered and then half-installed |
| Documentation layout | a one-screen README; one file per task under `docs/` (install, configuration, forking, autosync, testing); `docs/modules.md` generated by `installer/module_docs.py`; this file is the only place for reasons; each fact lives in one file and the others link to it | the single README had grown past 450 lines and repeated itself; a generated module reference can't drift from the manifests |
| Hyprland where it isn't packaged | `sway` declares `instead_of = ["hyprland"]`; a profile that asks for Hyprland gets Sway where Hyprland can't be installed, and keeps Hyprland everywhere else | Debian and Fedora ship no Hyprland; one profile should still give a working desktop there, without a second profile per distro |
| Tested updates | CI fast-forwards `stable` to a `main` commit once every container job passes; installations follow `stable`, development machines `main`; a checkout that tracks nothing defaults to `stable` | a commit that breaks CI never reaches a machine, and the fast-forward keeps the author's signature so trust still works |
| Lab host tools | an opt-in `testing` module (x86_64, needs `/dev/kvm`) holds the lab's host packages; `./tests/lab` reads the same list to check the host | one list for the menu, the lab and the VM workflow; it is for working on the dotfiles, so select-all never ticks it |
| `generic` profile | removed; `profiles/` holds the upstream machines only, and a new machine starts by copying the closest one or by picking a variant | picking the `generic` variant in the first-run menu does the same job, so the profile was a duplicate |
| Variant files | still supported (`variants/<v>/home/`, `system/`, `seed/`), used only by `hibernate` for the laptop's lid and sleep rules | settings replace per-variant file copies, but they only reach files in the home folder, not `/etc` |
| Hibernate | an opt-in module with a root-owned check that refuses swap that isn't on LUKS; it never touches swap or boot settings; on a laptop the lid falls back to a plain suspend when the check fails | the image holds unlocked passwords; a wrong boot change can lock you out, so that stays a manual step; a lid that does nothing would cook the laptop in a bag |
