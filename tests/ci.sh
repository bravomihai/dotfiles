#!/bin/sh
# Container CI entry point. Runs as root inside a fresh distro image:
# installs the test toolchain, then runs the suite and a dry run of every
# profile as an unprivileged user, the way a real machine would.
# Local use: docker run --rm -v "$PWD:/src:ro" archlinux:latest /src/tests/ci.sh
set -eu

# gsettings + schemas: the apply tests write GTK preferences through them.
. /etc/os-release
case "$ID" in
    arch) pacman -Syu --noconfirm --needed python python-pytest stow git glib2 gsettings-desktop-schemas >/dev/null ;;
    fedora) dnf install -y -q python3 python3-pytest stow git util-linux glib2 gsettings-desktop-schemas ;;
    debian) apt-get update -qq && apt-get install -y -qq python3 python3-pytest stow git libglib2.0-bin gsettings-desktop-schemas >/dev/null ;;
    *) echo "No CI recipe for $ID" >&2; exit 1 ;;
esac

src=$(cd -- "$(dirname -- "$0")/.." && pwd)
useradd -m ci
cp -r "$src" /home/ci/dotfiles
chown -R ci: /home/ci/dotfiles

# configs-only until package backends land (DESIGN.md build order, step 3).
su ci -c 'set -eu
cd ~/dotfiles
python3 -m pytest -q tests/
for profile in profiles/*.toml; do
    profile=${profile##*/}; profile=${profile%.toml}
    echo "== dry run: $profile"
    ./install.sh --profile "$profile" --dry-run --configs-only </dev/null
done'
