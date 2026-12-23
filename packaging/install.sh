#!/usr/bin/bash
# Installs or upgrades Legion Controls for the current user.
# Usage: install.sh [--no-start]    --no-start copies files without calling systemctl.
set -euo pipefail

fail() { echo "install.sh: $1" >&2; exit 1; }

start=true
case "${1-}" in
    "") ;;
    --no-start) start=false ;;
    *) fail "unknown option: $1" ;;
esac
[[ $EUID -ne 0 ]] || fail "run this as your normal user, without sudo"

packaging=$(dirname "$(realpath "$0")")
data=${XDG_DATA_HOME:-}
[[ $data == /* ]] || data=$HOME/.local/share
# PYTHONPATH separates entries with colons, and the generated files are line-based.
[[ $data != *[:$'\n']* ]] || fail "cannot install into a path containing a colon or line break: $data"

app=$data/legion-controls
staging=$app/.staging
icons=$data/icons/hicolor
command=$HOME/.local/bin/legion-controls
marker="# Made by the Legion Controls installer."  # uninstall.sh looks for this line too

# Prepare everything first, so a failure here leaves the installed version alone.
rm -rf "$staging"
mkdir -p "$staging" "$data"/{applications,systemd/user,dbus-1/services} "$icons/scalable/apps" "${command%/*}"
trap 'rm -rf "$staging"' EXIT
cp -R "$packaging/../legion_controls" "$staging/"
find "$staging" -name __pycache__ -prune -exec rm -rf {} +
/usr/bin/python3 -I -m compileall -q "$staging/legion_controls"
cp "$packaging/org.legioncontrols.App.svg" "$packaging/setup-cooling.sh" \
    "$packaging/setup-advanced.sh" "$packaging/setup-typing.sh" "$packaging/legion-controls-helper" "$staging/"
cp -R "$packaging/tuned" "$packaging/typing" "$staging/"

# systemd: C-style escapes inside quotes, and %% for a literal percent sign.
path=${app//\\/\\\\}
path=${path//\"/\\\"}
path=${path//%/%%}
# PYTHONSAFEPATH stops files in the home folder from shadowing Python modules.
cat > "$staging/legion-controls.service" <<UNIT
[Unit]
Description=Legion Controls
PartOf=graphical-session.target
After=graphical-session.target
StartLimitIntervalSec=60
StartLimitBurst=5

[Service]
Type=dbus
BusName=org.legioncontrols.Service
Environment="PYTHONPATH=$path" PYTHONSAFEPATH=1
ExecStart=/usr/bin/python3 -m legion_controls.service
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
UNIT

# Desktop entry: quoted arguments escape \ " \` and \$ with a backslash, then every
# backslash is doubled again because the value is itself an escaped string.
path=${app//\\/\\\\\\\\}
for character in '"' '`' '$'; do
    path=${path//"$character"/"\\\\$character"}
done
path=${path//%/%%}
cat > "$staging/org.legioncontrols.App.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Legion Controls
Comment=Power modes, charge limit and keyboard lighting
Exec=/usr/bin/env "PYTHONPATH=$path" PYTHONSAFEPATH=1 /usr/bin/python3 -m legion_controls.ui
Icon=org.legioncontrols.App
Categories=Settings;HardwareSettings;
Keywords=Lenovo;Legion;keyboard;battery;performance;
StartupNotify=true
DESKTOP

# Exec is required, but systemd does the starting. If it cannot, activation must fail
# instead of running a second copy.
cat > "$staging/org.legioncontrols.Service.service" <<DBUS
[D-BUS Service]
Name=org.legioncontrols.Service
Exec=/usr/bin/false
SystemdService=legion-controls.service
DBUS

cat > "$staging/legion-controls" <<COMMAND
#!/usr/bin/bash
$marker
PYTHONPATH=$(printf %q "$app") PYTHONSAFEPATH=1 exec /usr/bin/python3 -m legion_controls.cli "\$@"
COMMAND
chmod 755 "$staging/legion-controls"

# Swapping whole folders drops modules deleted since the last version.
if [[ -e $app/legion_controls ]]; then
    mv --exchange -T "$staging/legion_controls" "$app/legion_controls"
else
    mv -T "$staging/legion_controls" "$app/legion_controls"
fi
rm -rf "$app/tuned" "$app/typing"
mv "$staging/tuned" "$staging/typing" "$app/"
mv -f "$staging/setup-cooling.sh" "$staging/setup-advanced.sh" "$staging/setup-typing.sh" "$staging/legion-controls-helper" "$app/"
mv -f "$staging/org.legioncontrols.App.svg" "$icons/scalable/apps/"
mv -f "$staging/legion-controls.service" "$data/systemd/user/"
mv -f "$staging/org.legioncontrols.Service.service" "$data/dbus-1/services/"
mv -f "$staging/org.legioncontrols.App.desktop" "$data/applications/"
if [[ ! -e $command && ! -L $command ]] ||
    { [[ -f $command && ! -L $command ]] && grep -qsxF "$marker" "$command"; }; then
    mv -fT "$staging/legion-controls" "$command"
else
    echo "The legion-controls command was not installed, because another file is already at $command" >&2
fi
touch "$icons"  # GTK ignores an icon cache older than this folder.
echo "Installed in $app"

keyboard=missing
for device in /sys/class/hidraw/*; do
    if grep -qs '^HID_ID=0003:0000048D:0000C994$' "$device/device/uevent"; then
        [[ $keyboard == blocked ]] || keyboard=ready
        [[ -w /dev/${device##*/} ]] || keyboard=blocked
    fi
done
if [[ $keyboard == missing ]]; then
    echo "The Legion keyboard (USB 048d:c994) was not found, so lighting will not work."
elif [[ $keyboard == blocked ]]; then
    printf '\nYour user cannot write to the keyboard. To allow it, run:\n\n'
    printf '  sudo install -m 644 %q /etc/udev/rules.d/\n' "$packaging/70-legion-controls.rules"
    printf '  sudo udevadm control --reload\n'
    printf '  sudo udevadm trigger --subsystem-match=hidraw\n\n'
fi

if [[ ! -e /etc/tuned/profiles/legion-warm ]]; then
    printf '\nSmart Cooling needs one more step:\n\n  sudo %q\n\n' "$app/setup-cooling.sh"
fi

if $start; then
    systemctl --user daemon-reload
    # D-Bus does not watch a services folder that was created after login.
    systemctl --user reload dbus.service || true
    # Clears the restart limit in case the previous version kept crashing.
    systemctl --user reset-failed legion-controls.service 2>/dev/null || true
    systemctl --user enable legion-controls.service
    systemctl --user restart legion-controls.service ||
        fail "installed, but the service did not start. See: journalctl --user -u legion-controls"
    echo "Service started. Open Legion Controls from the app grid."
fi
