#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

# The launcher installs nothing. It only checks for Python and says how to get it.
if ! command -v python3 >/dev/null || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    hint='your package manager'
    if [[ -r /etc/os-release ]]; then
        ids=$(. /etc/os-release; echo " ${ID:-} ${ID_LIKE:-} ")
        case "$ids" in
            *" arch "*) hint='sudo pacman -S --needed python' ;;
            *" debian "*|*" ubuntu "*) hint='sudo apt-get install python3' ;;
            *" fedora "*|*" rhel "*) hint='sudo dnf install python3' ;;
        esac
    fi
    echo "Python 3.11+ required. Install it with: $hint" >&2
    exit 1
fi
exec python3 -IB installer/main.py "$@"
