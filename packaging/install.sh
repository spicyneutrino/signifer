#!/usr/bin/bash
# Installs or upgrades Signifer for the current user.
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

app=$data/signifer
staging=$app/.staging
icons=$data/icons/hicolor
command=$HOME/.local/bin/signifer
uuid=signifer@spicyneutrino.github.io
extension=$data/gnome-shell/extensions/$uuid
marker="# Made by the Signifer installer."  # uninstall.sh looks for this line too

# One lock for this script, uninstall.sh and the updater, which passes on the one it already has.
mkdir -p "$data"
lock=${SIGNIFER_LOCK:-}
[[ $lock ]] || exec {lock}<"$data"
flock -w 180 "$lock" || fail "another copy of this script, uninstall.sh or an update is still running"

# Prepare everything first, so a failure here leaves the installed version alone.
rm -rf "$staging"
mkdir -p "$staging" "$data"/{applications,metainfo,systemd/user,dbus-1/services} "$icons/scalable/apps" "${command%/*}" "${extension%/*}"
trap 'rm -rf "$staging"' EXIT
cp -R "$packaging/../signifer" "$staging/"
find "$staging" -name __pycache__ -prune -exec rm -rf {} +
/usr/bin/python3 -I -m compileall -q "$staging/signifer"
cp "$packaging/../assets/icon.svg" "$staging/io.github.spicyneutrino.Signifer.svg"
cp "$packaging/io.github.spicyneutrino.Signifer.metainfo.xml" "$packaging/setup-cooling.sh" \
    "$packaging/setup-advanced.sh" "$packaging/setup-typing.sh" "$packaging/signifer-helper" "$staging/"
cp -R "$packaging/tuned" "$packaging/typing" "$packaging/shell-extension" "$staging/"

# systemd: C-style escapes inside quotes, and %% for a literal percent sign.
path=${app//\\/\\\\}
path=${path//\"/\\\"}
path=${path//%/%%}
# PYTHONSAFEPATH stops files in the home folder from shadowing Python modules.
cat > "$staging/signifer.service" <<UNIT
[Unit]
Description=Signifer
PartOf=graphical-session.target
After=graphical-session.target
StartLimitIntervalSec=60
StartLimitBurst=5

[Service]
Type=dbus
BusName=io.github.spicyneutrino.Signifer.Service
Environment="PYTHONPATH=$path" PYTHONSAFEPATH=1
ExecStart=/usr/bin/python3 -m signifer.service
Restart=on-failure
RestartSec=2
UMask=0077
LimitCORE=0

[Install]
WantedBy=graphical-session.target
UNIT

# The window turns this timer on when the user wants automatic checks.
cat > "$staging/signifer-update.service" <<UNIT
[Unit]
Description=Check for a new version of Signifer
StartLimitIntervalSec=6h
StartLimitBurst=4

[Service]
Type=oneshot
TimeoutStartSec=30min
UMask=0077
LimitCORE=0
# After a night asleep the timer is due at once, before there is a network.
Restart=on-failure
RestartSec=10min
Environment="PYTHONPATH=$path" PYTHONSAFEPATH=1
ExecStart=/usr/bin/python3 -m signifer.update auto
UNIT
cat > "$staging/signifer-update.timer" <<UNIT
[Unit]
Description=Check for a new version of Signifer once a day

[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
UNIT

# Desktop entry: quoted arguments escape \ " \` and \$ with a backslash, then every
# backslash is doubled again because the value is itself an escaped string.
path=${app//\\/\\\\\\\\}
for character in '"' '`' '$'; do
    path=${path//"$character"/"\\\\$character"}
done
path=${path//%/%%}
cat > "$staging/io.github.spicyneutrino.Signifer.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Signifer
Comment=Power modes, charge limit and keyboard lighting
Exec=/usr/bin/env "PYTHONPATH=$path" PYTHONSAFEPATH=1 /usr/bin/python3 -m signifer.ui
Icon=io.github.spicyneutrino.Signifer
Categories=GNOME;GTK;Settings;HardwareSettings;
Keywords=Lenovo;Legion;keyboard;RGB;backlight;lighting;battery;charge;power;performance;fan;cooling;refresh;
StartupNotify=true
DESKTOP

# Exec is required, but systemd does the starting. If it cannot, activation must fail
# instead of running a second copy.
cat > "$staging/io.github.spicyneutrino.Signifer.Service.service" <<DBUS
[D-BUS Service]
Name=io.github.spicyneutrino.Signifer.Service
Exec=/usr/bin/false
SystemdService=signifer.service
DBUS

cat > "$staging/command" <<COMMAND
#!/usr/bin/bash
$marker
PYTHONPATH=$(printf %q "$app") PYTHONSAFEPATH=1 exec /usr/bin/python3 -m signifer.cli "\$@"
COMMAND
chmod 755 "$staging/command"

# A restart in the middle of a scene or a password prompt would lose it. An older service does not say, which counts as no.
wait_until_idle() {
    systemctl --user --quiet is-active signifer.service || return 0
    local answer unanswered=0
    for _ in {1..60}; do
        if answer=$(gdbus call --session --timeout 5 --dest io.github.spicyneutrino.Signifer.Service \
            --object-path /io/github/spicyneutrino/Signifer/Service \
            --method io.github.spicyneutrino.Signifer.Service.GetState 2>/dev/null); then
            unanswered=0
            /usr/bin/python3 -I -c 'import ast, json, sys
sys.exit(json.loads(ast.literal_eval(sys.stdin.read())[0]).get("busy") is not True)' 2>/dev/null <<< "$answer" || return 0
        else
            ((++unanswered < 3)) || return 0  # it hangs, and a new version may be what helps
        fi
        sleep 1
    done
    return 1
}
if $start; then
    wait_until_idle || fail "nothing was changed, because Signifer is still busy or waits for a password. Try again later"
fi
# Automatic updates name the file that allows them, which may be gone by now.
[[ ! ${SIGNIFER_ALLOWED-} || -e $SIGNIFER_ALLOWED ]] || fail "nothing was changed, because automatic updates were turned off"

# From here an interruption leaves each folder complete, old or new. The old ones stay in $staging until the end.
place() {
    if [[ -e $2 || -L $2 ]]; then mv --exchange -T "$1" "$2"; else mv -T "$1" "$2"; fi
}
sync -f "$staging"  # a power failure must not leave a new version with empty files
place "$staging/tuned" "$app/tuned"
place "$staging/typing" "$app/typing"
place "$staging/shell-extension" "$extension"
mv -f "$staging/setup-cooling.sh" "$staging/setup-advanced.sh" "$staging/setup-typing.sh" "$staging/signifer-helper" "$app/"
mv -f "$staging/io.github.spicyneutrino.Signifer.svg" "$icons/scalable/apps/"
mv -f "$staging"/signifer{,-update}.service "$staging/signifer-update.timer" "$data/systemd/user/"
mv -f "$staging/io.github.spicyneutrino.Signifer.Service.service" "$data/dbus-1/services/"
mv -f "$staging/io.github.spicyneutrino.Signifer.desktop" "$data/applications/"
mv -f "$staging/io.github.spicyneutrino.Signifer.metainfo.xml" "$data/metainfo/"
if [[ ! -e $command && ! -L $command ]] ||
    { [[ -f $command && ! -L $command ]] && grep -qsxF "$marker" "$command"; }; then
    mv -fT "$staging/command" "$command"
else
    echo "The signifer command was not installed, because another file is already at $command" >&2
fi
# Last, because it has the version number: after an interruption the update is offered again.
place "$staging/signifer" "$app/signifer"
touch "$icons"  # GTK ignores an icon cache older than this folder.
echo "Installed in $app"
echo "For scenes in GNOME's Quick Settings, log out and in once, then run: gnome-extensions enable $uuid"

keyboard=missing
for device in /sys/class/hidraw/*; do
    if grep -qsE '^HID_ID=0003:0000048D:0000C9(55|63|65|73|75|83|84|85|93|94|95)$' "$device/device/uevent"; then
        [[ $keyboard == blocked ]] || keyboard=ready
        [[ -w /dev/${device##*/} ]] || keyboard=blocked
    fi
done
if [[ $keyboard == missing ]]; then
    echo "A keyboard this app can light was not found, so lighting will not work."
elif [[ $keyboard == blocked ]]; then
    printf '\nYour user cannot write to the keyboard. To allow it, run:\n\n'
    printf '  sudo install -m 644 %q /etc/udev/rules.d/\n' "$packaging/70-signifer.rules"
    printf '  sudo udevadm control --reload\n'
    printf '  sudo udevadm trigger --subsystem-match=hidraw\n\n'
fi

if [[ ! -e /etc/tuned/profiles/signifer-warm ]]; then
    printf '\nSmart Cooling needs one more step:\n\n  sudo %q\n\n' "$app/setup-cooling.sh"
fi

if $start; then
    systemctl --user daemon-reload
    # D-Bus does not watch a services folder that was created after login.
    systemctl --user reload dbus.service || true
    # Clears the restart limit in case the previous version kept crashing.
    systemctl --user reset-failed signifer.service 2>/dev/null || true
    systemctl --user enable signifer.service
    wait_until_idle || fail "installed, but Signifer is busy or waits for a password. Log out and in to start the new version"
    systemctl --user restart signifer.service ||
        fail "installed, but the service did not start. See: journalctl --user -u signifer"
    echo "Service started. Open Signifer from the app grid."
fi
