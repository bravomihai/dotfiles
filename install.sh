#!/usr/bin/env bash
set -eu
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if ! command -v python3 >/dev/null; then
    for arg in "$@"; do
        case "$arg" in
            --dry-run|--check|--sync|--configs-only|--remove|--list|--help|-h)
                echo 'Python 3.11+ required. Install with sudo pacman -Syu --needed python' >&2
                exit 1 ;;
        esac
    done
    if (( EUID == 0 )) || ! command -v sudo >/dev/null; then
        echo 'Run as a regular Arch user with sudo access.' >&2
        exit 1
    fi
    echo 'Python is required to start the installer.'
    sudo pacman -Syu --needed python
fi
exec python3 -IB installer/main.py "$@"
