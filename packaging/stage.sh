#!/usr/bin/bash
# Fills a folder with what a system package installs. The RPM, deb and Arch packages all use it.
# Usage: stage.sh FOLDER    as a normal user, because install.sh refuses root and fakeroot.
set -euo pipefail

packaging=$(dirname "$(realpath "$0")")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
umask 022
usr=$work/root/usr
app=$usr/share/signifer
mkdir -p "$usr"/{bin,share,lib/{systemd/user,udev/rules.d,tuned/profiles}}

HOME=$work/home XDG_DATA_HOME=$usr/share "$packaging/install.sh" --no-start >/dev/null
mv "$work/home/.local/bin/signifer" "$usr/bin/"
mv "$usr/share/systemd/user/signifer.service" "$usr/lib/systemd/user/"
mv "$app/tuned"/* "$usr/lib/tuned/profiles/"
rm -r "$usr/share/systemd" "$app/tuned" "$app/setup-cooling.sh"
install -m 644 "$packaging/70-signifer.rules" "$usr/lib/udev/rules.d/"
sed -i 's|PYTHONPATH=.*/usr/share/signifer|PYTHONPATH=/usr/share/signifer|' "$usr/bin/signifer" "$usr/lib/systemd/user/signifer.service" "$usr/share/applications"/*.desktop
# install.sh compiled these for the temporary folder. Each package compiles them again.
find "$app" -name __pycache__ -prune -exec rm -r {} +

mkdir -p "$1"
cp -a "$work/root/." "$1/"
