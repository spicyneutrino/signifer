#!/usr/bin/bash
# Builds signifer_VERSION_all.deb in the current folder, for Debian 13, Ubuntu 26.04 and newer.
# Usage: build-deb.sh    as a normal user
set -euo pipefail

packaging=$(dirname "$(realpath "$0")")
version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$packaging/../signifer/__init__.py")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
umask 022
root=$work/root
"$packaging/stage.sh" "$root"

doc=$root/usr/share/doc/signifer
mkdir -p "$doc" "$root/DEBIAN"
cp -R "$packaging/../README.md" "$packaging/../docs" "$doc/"
{
    echo "Copyright 2026 spicyneutrino, https://github.com/spicyneutrino/signifer"
    echo "License: GPL-3.0-only, with no warranty. The text is in /usr/share/common-licenses/GPL-3."
    echo
    cat "$packaging/../THIRD-PARTY-NOTICES"
} > "$doc/copyright"

cat > "$root/DEBIAN/control" <<CONTROL
Package: signifer
Version: $version
Architecture: all
Maintainer: spicyneutrino <spicyneutrino.dev@proton.me>
Installed-Size: $(du -sk --exclude=DEBIAN "$root" | cut -f1)
Depends: python3 (>= 3.13), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.7), librsvg2-common, hicolor-icon-theme, dbus-user-session, udev
Recommends: pipewire-bin
Section: utils
Priority: optional
Homepage: https://github.com/spicyneutrino/signifer
Description: Controls for Lenovo Legion laptops
 Keyboard lighting, power modes, battery and cooling for Lenovo Legion laptops
 on GNOME. Made for and tested on the Legion 5 16IRX9, machine type 83DG.
 .
 The package adds a udev rule that lets every program, also those of other
 accounts, write to the keyboard's lighting device. Advanced settings and
 lighting that follows your typing stay off until you run their setup scripts
 as administrator.
CONTROL

cat > "$root/DEBIAN/postinst" <<'SCRIPT'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
    py3compile -p signifer /usr/share/signifer
    if [ -d /run/systemd/system ]; then
        deb-systemd-invoke --user daemon-reload || true
        # Only on an upgrade, and only where it runs or is enabled.
        [ -z "$2" ] || deb-systemd-invoke --user restart signifer.service || true
        udevadm control --reload && udevadm trigger --subsystem-match=hidraw || true
    fi
fi
SCRIPT
cat > "$root/DEBIAN/prerm" <<'SCRIPT'
#!/bin/sh
set -e
if [ "$1" = remove ] && [ -d /run/systemd/system ]; then
    deb-systemd-invoke --user stop signifer.service || true
fi
py3clean -p signifer
SCRIPT
cat > "$root/DEBIAN/postrm" <<'SCRIPT'
#!/bin/sh
set -e
if [ "$1" = remove ] && [ -d /run/systemd/system ]; then
    deb-systemd-invoke --user daemon-reload || true
fi
SCRIPT
chmod 755 "$root/DEBIAN"/{postinst,prerm,postrm}

dpkg-deb --root-owner-group --build "$root" "signifer_${version}_all.deb"
