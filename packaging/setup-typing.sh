#!/usr/bin/bash
# Adds or removes the small reader that the lighting which follows your typing needs.
# Usage: sudo setup-typing.sh [--private | --shared | --remove]
#   --private  also stop your other programs from reading the built-in keyboard's raw key presses
#   --shared   undo --private
set -euo pipefail

source=$(dirname "$(realpath "$0")")/typing
[[ $EUID -eq 0 ]] || { echo "Run this with sudo." >&2; exit 1; }

apply_rules() {
    udevadm control --reload
    udevadm trigger --action=change --subsystem-match=hidraw
    udevadm settle
}

add_reader() {
    [[ ${SUDO_UID:-0} -ne 0 ]] || { echo "Run this with sudo from your own account." >&2; exit 1; }
    install -D -o root -g root -m 755 "$source/legion-controls-typing" /usr/local/libexec/legion-controls-typing
    install -m 644 "$source/legion-controls-typing.service" /etc/systemd/system/
    sed "s/@USER@/$SUDO_UID/" "$source/legion-controls-typing.socket" \
        > /etc/systemd/system/legion-controls-typing.socket
    chmod 644 /etc/systemd/system/legion-controls-typing.socket
    systemctl daemon-reload
    systemctl enable --quiet legion-controls-typing.socket
    systemctl stop legion-controls-typing.service
    systemctl restart legion-controls-typing.socket
    echo "Lighting that follows your typing is ready."
}

case "${1-}" in
    "") add_reader ;;
    --private)
        add_reader
        install -D -m 644 "$source/93-legion-private-keyboard.rules" -t /etc/udev/rules.d
        apply_rules
        echo "Other programs can no longer read the built-in keyboard." ;;
    --shared)
        rm -f /etc/udev/rules.d/93-legion-private-keyboard.rules
        apply_rules
        echo "The built-in keyboard is open to other programs again, if your system allows it." ;;
    --remove)
        systemctl disable --quiet --now legion-controls-typing.socket 2>/dev/null || true
        systemctl stop legion-controls-typing.service 2>/dev/null || true
        rm -f /usr/local/libexec/legion-controls-typing
        rm -f /etc/systemd/system/legion-controls-typing.service
        rm -f /etc/systemd/system/legion-controls-typing.socket
        systemctl daemon-reload
        echo "The reader is removed."
        [[ ! -e /etc/udev/rules.d/93-legion-private-keyboard.rules ]] ||
            echo "The built-in keyboard is still private. To undo that too, use --shared." ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
esac
