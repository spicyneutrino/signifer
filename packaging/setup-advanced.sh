#!/usr/bin/bash
# Adds or removes the helper that changes settings only root can change.
# Usage: sudo setup-advanced.sh [--remove]
set -euo pipefail

target=/usr/local/libexec/signifer-helper
[[ $EUID -eq 0 ]] || { echo "Run this with sudo." >&2; exit 1; }
case "${1-}" in
    "")
        install -D -o root -g root -m 755 "$(dirname "$(realpath "$0")")/signifer-helper" "$target"
        # Up to 0.2.0 the helper could leave this open to other accounts.
        [[ ! -d /var/lib/signifer ]] || chmod -R go-w /var/lib/signifer
        echo "Advanced settings are ready. Each change asks for your password." ;;
    --remove)
        if [[ -x $target ]]; then
            if ! "$target" reset; then
                echo "Some settings could not be reset, so nothing was removed. Try again after a restart." >&2
                echo "To remove it without resetting them: sudo rm -r $target /var/lib/signifer" >&2
                exit 1
            fi
            rm -rf /var/lib/signifer "$target"
        fi
        echo "Advanced settings removed" ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
esac
