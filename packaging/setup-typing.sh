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
    udevadm trigger --action=change --subsystem-match=usb --attr-match=idVendor=048d
    udevadm settle
}

add_reader() {
    [[ ${SUDO_UID:-0} -ne 0 ]] || { echo "Run this with sudo from your own account." >&2; exit 1; }
    install -D -o root -g root -m 755 "$source/signifer-typing" /usr/local/libexec/signifer-typing
    install -m 644 "$source/signifer-typing.service" /etc/systemd/system/
    sed "s/@USER@/$SUDO_UID/" "$source/signifer-typing.socket" \
        > /etc/systemd/system/signifer-typing.socket
    chmod 644 /etc/systemd/system/signifer-typing.socket
    systemctl daemon-reload
    systemctl enable --quiet signifer-typing.socket
    systemctl stop signifer-typing.service
    systemctl restart signifer-typing.socket
    echo "Lighting that follows your typing is ready."
}

# Whether the rule did not work for a device that it names.
still_readable() {
    local device path ids='c9(55|63|65|73|75|83|84|85|92|93|94|95)'
    for device in /sys/class/hidraw/*; do
        path=$(realpath "$device")
        # The second one of c994 has no keys, only the lighting.
        if [[ -e $device && ${path,,} =~ :048d:$ids\. && ! ${path,,} =~ :1\.[^0]/.*:c994\. ]] &&
            (( 8#$(stat -c %a "/dev/${device##*/}") & 8#044 )); then
            return 0
        fi
    done
    # Reading the keys from the USB device takes the right to write.
    for device in /sys/bus/usb/devices/*; do
        if grep -qsx 048d "$device/idVendor" && grep -qsxE "$ids" "$device/idProduct" &&
            (( 8#$(stat -c %a "/dev/$(sed -n 's/^DEVNAME=//p' "$device/uevent")") & 8#022 )); then
            return 0
        fi
    done
    return 1
}

case "${1-}" in
    "") add_reader ;;
    --private)
        add_reader
        install -D -m 644 "$source/93-signifer-private-keyboard.rules" -t /etc/udev/rules.d
        apply_rules
        if still_readable; then
            echo "Other programs can still read the built-in keyboard. Another rule in /etc/udev/rules.d or" >&2
            echo "/usr/lib/udev/rules.d may open it again." >&2
            exit 1
        fi
        if grep -qs '^HID_ID=0003:0000048D:0000C994$' /sys/class/hidraw/*/device/uevent; then
            echo "Other programs can no longer read key presses of the built-in keyboard."
        else
            echo "Other programs can no longer read from the Legion keyboard devices this app knows."
            echo "This has not been checked on your laptop, whose keys may be on another device."
        fi
        echo "Those that already had it open can, until you restart the laptop." ;;
    --shared)
        rm -f /etc/udev/rules.d/93-signifer-private-keyboard.rules
        # As a device starts out. Without another rule for it, udev would leave what the removed one set.
        for device in /sys/class/hidraw/*; do
            path=$(realpath "$device")
            [[ ! -e $device || ! ${path,,} =~ :048d: ]] || chmod 0600 "/dev/${device##*/}"
        done
        apply_rules
        echo "The built-in keyboard is open to other programs again, if your system allows it." ;;
    --remove)
        systemctl disable --quiet --now signifer-typing.socket 2>/dev/null || true
        systemctl stop signifer-typing.service 2>/dev/null || true
        rm -f /usr/local/libexec/signifer-typing
        rm -f /etc/systemd/system/signifer-typing.service
        rm -f /etc/systemd/system/signifer-typing.socket
        systemctl daemon-reload
        echo "The reader is removed."
        [[ ! -e /etc/udev/rules.d/93-signifer-private-keyboard.rules ]] ||
            echo "The built-in keyboard is still private. To undo that too, use --shared." ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
esac
