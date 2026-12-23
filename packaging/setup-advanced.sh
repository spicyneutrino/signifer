#!/usr/bin/bash
# Adds or removes the helper that changes settings only root can change.
# Usage: sudo setup-advanced.sh [--remove]
set -euo pipefail

target=/usr/local/libexec/signifer-helper
[[ $EUID -eq 0 ]] || { echo "Run this with sudo." >&2; exit 1; }
case "${1-}" in
    "")
        install -D -o root -g root -m 755 "$(dirname "$(realpath "$0")")/signifer-helper" "$target"
        echo "Advanced settings are ready. Each change asks for your password." ;;
    --remove)
        if [[ ! -x $target ]] || "$target" reset; then
            rm -rf /var/lib/signifer
        else
            echo "Some settings could not be reset. What they were is in /var/lib/signifer." >&2
        fi
        rm -f "$target"
        echo "Advanced settings removed" ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
esac
