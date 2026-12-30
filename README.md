# Linux dotfiles

One repo and one installer for a desktop, a laptop and a headless server. It installs packages through pacman (plus AUR), apt or dnf, links config files with GNU Stow, and keeps every machine current by pulling signed commits. Other distros get user files only.

<!-- Screenshot: add docs/screenshot.png and show it here. -->

## Quick start

You need Git, Python 3.11+ and sudo. Run as your regular user. Choose `stable` for machines that should receive updates after CI passes.

```bash
git clone -b stable https://github.com/bravomihai/dotfiles.git ~/dotfiles
cd ~/dotfiles
./install.sh --dry-run
./install.sh
```

For development, [fork the repository and work on `main`](docs/forking.md). On first install, auto-sync follows the checkout's upstream branch. [Add the signing keys you trust](docs/autosync.md#trust) to allow automatic updates.

## Docs

| Read | For |
| --- | --- |
| [Install](docs/install.md) | running the installer, the menu, sync, health, logs, undo |
| [Configuration](docs/configuration.md) | variants, profiles, settings and `~/.config/dotfiles/config.toml` |
| [Forking](docs/forking.md) | making it yours and staying in step with upstream |
| [Auto-sync](docs/autosync.md) | how machines update themselves and whom they trust |
| [Modules](docs/modules.md) | every module, option and setting |
| [Hibernate](docs/hibernate.md) | saving the session to disk, and what a machine needs for it |
| [Testing](docs/testing.md) | unit tests, containers and the VM lab |
| [Design](docs/design.md) | why it works this way |
