#!/usr/bin/bash
# Removes Signifer for the current user.
# Usage: uninstall.sh [--purge] [--no-start]
#   --purge     also delete settings
#   --no-start  do not call systemctl; for copies installed with install.sh --no-start
set -euo pipefail

purge=false
systemd=true
restored=true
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
app=$data/signifer
unit=$data/systemd/user/signifer.service
command=$HOME/.local/bin/signifer

# Shared with install.sh and the updater, which looks again whether this copy exists once it has the lock.
mkdir -p "$data"
exec {lock}<"$data"
flock -w 180 "$lock" || { echo "uninstall.sh: an installation or update is still running" >&2; exit 1; }

# Whether the settings say what to give back. Also if they cannot be read, because then they may.
owed() {
    ! /usr/bin/python3 -I - "$config/signifer/config.json" 2>/dev/null <<'EOP'
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as file:
        settings = json.load(file)
except FileNotFoundError:
    sys.exit()
sys.exit(any(settings.get(name) for name in ("held", "cooling_base", "charge_full_once")))
EOP
}

# How often damaged settings were put aside.
damaged() { find "$config/signifer" -name 'config.json.bad*' 2>/dev/null | wc -l; }
damaged_before=$(damaged) || true

if $systemd && [[ -e $unit ]]; then
    # Give back what a rule, a full charge or Smart Cooling changed for a while.
    # A stopped service may still have to, and the call starts it.
    if systemctl --user --quiet is-active signifer.service || owed; then
        gdbus call --session --timeout 90 --dest io.github.spicyneutrino.Signifer.Service \
            --object-path /io/github/spicyneutrino/Signifer/Service --method io.github.spicyneutrino.Signifer.Service.Restore >/dev/null ||
            { restored=false; echo "Some settings could not be restored. Check your power mode, refresh rate and charge limit." >&2; }
    fi
    systemctl --user disable --now signifer.service
fi
if $systemd && [[ -e $data/systemd/user/signifer-update.timer ]]; then
    systemctl --user disable --now signifer-update.timer
    systemctl --user stop signifer-update.service
fi
if owed || [[ $(damaged) != "$damaged_before" ]]; then
    restored=false
fi
rm -rf "$app/signifer" "$app/tuned" "$app/typing" "$app/.staging" "$app/.updates" \
    "$data/gnome-shell/extensions/signifer@spicyneutrino.github.io"
rm -f "$unit" "$data"/systemd/user/signifer-update.{service,timer} \
    "$data/systemd/timers/stamp-signifer-update.timer" "$app"/{setup-cooling.sh,setup-advanced.sh,setup-typing.sh,signifer-helper} \
    "$data/dbus-1/services/io.github.spicyneutrino.Signifer.Service.service" \
    "$data/applications/io.github.spicyneutrino.Signifer.desktop" \
    "$data/metainfo/io.github.spicyneutrino.Signifer.metainfo.xml" \
    "$data/icons/hicolor/scalable/apps/io.github.spicyneutrino.Signifer.svg"
if [[ -f $command && ! -L $command ]] &&
    grep -qsxF "# Made by the Signifer installer." "$command"; then
    rm -f "$command"
fi
[[ ! -d $app ]] || rmdir --ignore-fail-on-non-empty "$app"
if $systemd; then
    systemctl --user daemon-reload
fi

if $purge && ! $restored; then
    echo "Removed Signifer. Its settings are still in $config/signifer, because they may say what to restore. Install it again to try that."
elif $purge; then
    rm -rf "$config/signifer"
    echo "Removed Signifer and its settings."
else
    echo "Removed Signifer. Settings, if any, are still in $config/signifer"
fi
if [[ -e /etc/tuned/profiles/signifer-warm ]]; then
    echo "To remove the cooling profiles too: sudo rm -r /etc/tuned/profiles/signifer-{warm,hot}"
fi
if [[ -e /usr/local/libexec/signifer-helper ]]; then
    echo "To reset and remove the advanced settings too: sudo $(dirname "$(realpath "$0")")/setup-advanced.sh --remove"
fi
if [[ -e /usr/local/libexec/signifer-typing ]]; then
    echo "To remove the typing reader too: sudo $(dirname "$(realpath "$0")")/setup-typing.sh --remove"
fi
if [[ -e /etc/udev/rules.d/93-signifer-private-keyboard.rules ]]; then
    echo "The built-in keyboard stays private. To undo that: sudo rm /etc/udev/rules.d/93-signifer-private-keyboard.rules"
fi
if [[ -e /etc/udev/rules.d/70-signifer.rules ]]; then
    echo "To remove the keyboard rule too: sudo rm /etc/udev/rules.d/70-signifer.rules"
fi
