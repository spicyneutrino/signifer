#!/usr/bin/bash
# Adds or removes the two TuneD profiles that Smart Cooling switches between.
# Usage: sudo setup-cooling.sh [--remove]
set -euo pipefail

target=/etc/tuned/profiles
[[ $EUID -eq 0 ]] || { echo "Run this with sudo." >&2; exit 1; }
case "${1-}" in
    "")
        source=$(dirname "$(realpath "$0")")/tuned
        for name in signifer-warm signifer-hot; do
            install -D -m 644 "$source/$name/tuned.conf" "$target/$name/tuned.conf"
        done
        echo "Smart Cooling profiles installed in $target" ;;
    --remove)
        [[ $(tuned-adm active) != *signifer-* ]] || tuned-adm profile balanced
        rm -rf "$target/signifer-warm" "$target/signifer-hot"
        echo "Smart Cooling profiles removed" ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
esac
