#!/usr/bin/bash
# Removes Legion Controls for the current user.
# Usage: uninstall.sh [--purge] [--no-start]
#   --purge     also delete settings
#   --no-start  do not call systemctl; for copies installed with install.sh --no-start
set -euo pipefail

purge=false
systemd=true
for option in "$@"; do
    case "$option" in
        --purge) purge=true ;;
        --no-start) systemd=false ;;
        *) echo "uninstall.sh: unknown option: $option" >&2; exit 1 ;;
    esac
done

data=${XDG_DATA_HOME:-}
[[ $data == /* ]] || data=$HOME/.local/share
config=${XDG_CONFIG_HOME:-}
[[ $config == /* ]] || config=$HOME/.config
app=$data/legion-controls
unit=$data/systemd/user/legion-controls.service
command=$HOME/.local/bin/legion-controls

if $systemd && [[ -e $unit ]]; then
    # Give back what a rule, a full charge or Smart Cooling changed for a while.
    if systemctl --user --quiet is-active legion-controls.service; then
        gdbus call --session --timeout 40 --dest org.legioncontrols.Service \
            --object-path /org/legioncontrols/Service --method org.legioncontrols.Service.Restore >/dev/null ||
            echo "Some settings could not be restored. Check your power mode and charge limit." >&2
    fi
    systemctl --user disable --now legion-controls.service
fi
rm -rf "$app/legion_controls" "$app/tuned" "$app/typing" "$app/.staging"
rm -f "$unit" "$app"/{setup-cooling.sh,setup-advanced.sh,setup-typing.sh,legion-controls-helper} \
    "$data/dbus-1/services/org.legioncontrols.Service.service" \
    "$data/applications/org.legioncontrols.App.desktop" \
    "$data/icons/hicolor/scalable/apps/org.legioncontrols.App.svg"
if [[ -f $command && ! -L $command ]] &&
    grep -qsxF "# Made by the Legion Controls installer." "$command"; then
    rm -f "$command"
fi
[[ ! -d $app ]] || rmdir --ignore-fail-on-non-empty "$app"
if $systemd; then
    systemctl --user daemon-reload
fi

if $purge; then
    rm -rf "$config/legion-controls"
    echo "Removed Legion Controls and its settings."
else
    echo "Removed Legion Controls. Settings, if any, are still in $config/legion-controls"
fi
if [[ -e /etc/tuned/profiles/legion-warm ]]; then
    echo "To remove the cooling profiles too: sudo rm -r /etc/tuned/profiles/legion-{warm,hot}"
fi
if [[ -e /usr/local/libexec/legion-controls-helper ]]; then
    echo "To reset and remove the advanced settings too: sudo $(dirname "$(realpath "$0")")/setup-advanced.sh --remove"
fi
if [[ -e /usr/local/libexec/legion-controls-typing ]]; then
    echo "To remove the typing reader too: sudo $(dirname "$(realpath "$0")")/setup-typing.sh --remove"
fi
if [[ -e /etc/udev/rules.d/93-legion-private-keyboard.rules ]]; then
    echo "The built-in keyboard stays private. To undo that: sudo rm /etc/udev/rules.d/93-legion-private-keyboard.rules"
fi
if [[ -e /etc/udev/rules.d/70-legion-controls.rules ]]; then
    echo "To remove the keyboard rule too: sudo rm /etc/udev/rules.d/70-legion-controls.rules"
fi
