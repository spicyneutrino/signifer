# The generated files come from install.sh, so their text is in one place. It refuses root, so build as a normal user.
Name:           signifer
Version:        0.1.2
Release:        1%{?dist}
Summary:        Controls for Lenovo Legion laptops
License:        GPL-3.0-only AND MIT
URL:            https://github.com/spicyneutrino/signifer
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  python3-devel
BuildRequires:  systemd-rpm-macros
BuildRequires:  desktop-file-utils
# For the tests
BuildRequires:  python3-gobject
BuildRequires:  gobject-introspection
BuildRequires:  gtk4
BuildRequires:  libadwaita
BuildRequires:  dbus-daemon
BuildRequires:  systemd
BuildRequires:  util-linux

Requires:       python3-gobject
Requires:       gobject-introspection
Requires:       gtk4
Requires:       libadwaita
Requires:       hicolor-icon-theme
Requires:       systemd-udev
# Lighting that follows music
Recommends:     pipewire-utils

%description
Keyboard lighting, power modes, battery and cooling for Lenovo Legion laptops
on GNOME. Made for and tested on the Legion 5 16IRX9, machine type 83DG.

The package adds a udev rule that lets every program, also those of other
accounts, write to the keyboard's lighting device. Advanced settings and
lighting that follows your typing stay off until you run their setup scripts
as administrator.

%prep
%autosetup

%build

%install
HOME=$PWD/home XDG_DATA_HOME=%{buildroot}%{_datadir} packaging/install.sh --no-start
app=%{buildroot}%{_datadir}/%{name}
install -d %{buildroot}{%{_bindir},%{_userunitdir},%{_udevrulesdir},%{_prefix}/lib/tuned/profiles}
mv home/.local/bin/%{name} %{buildroot}%{_bindir}/
mv %{buildroot}%{_datadir}/systemd/user/%{name}.service %{buildroot}%{_userunitdir}/
mv $app/tuned/* %{buildroot}%{_prefix}/lib/tuned/profiles/
rm -r %{buildroot}%{_datadir}/systemd $app/tuned $app/setup-cooling.sh
install -m 644 packaging/70-signifer.rules %{buildroot}%{_udevrulesdir}/
sed -i 's|%{buildroot}||' %{buildroot}%{_bindir}/%{name} %{buildroot}%{_userunitdir}/%{name}.service \
    %{buildroot}%{_datadir}/applications/*.desktop
# install.sh compiled these for the build folder.
find $app -name __pycache__ -prune -exec rm -r {} +
%py_byte_compile %{python3} $app

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/*.desktop
# test_ui needs a display server and minutes, so only CI runs it.
export XDG_RUNTIME_DIR=$(mktemp -d)
%{python3} -W ignore -m unittest $(ls tests/test_*.py | grep -v test_ui | sed 's#/#.#;s/.py$//')

%post
%systemd_user_post %{name}.service
udevadm control --reload && udevadm trigger --subsystem-match=hidraw || :

%preun
%systemd_user_preun %{name}.service

%postun
%systemd_user_postun_with_restart %{name}.service

%files
%license LICENSE THIRD-PARTY-NOTICES
%doc README.md
%{_bindir}/%{name}
%{_datadir}/%{name}/
%{_datadir}/applications/io.github.spicyneutrino.Signifer.desktop
%{_datadir}/dbus-1/services/io.github.spicyneutrino.Signifer.Service.service
%{_datadir}/icons/hicolor/scalable/apps/io.github.spicyneutrino.Signifer.svg
%{_datadir}/gnome-shell/extensions/signifer@spicyneutrino.github.io/
%{_userunitdir}/%{name}.service
%{_udevrulesdir}/70-signifer.rules
# TuneD and GNOME Shell are optional, so they may not be there to own their folders.
%dir %{_datadir}/gnome-shell
%dir %{_datadir}/gnome-shell/extensions
%dir %{_prefix}/lib/tuned
%dir %{_prefix}/lib/tuned/profiles
%{_prefix}/lib/tuned/profiles/signifer-*/

%changelog
* Wed Dec 23 2026 spicyneutrino <107169289+spicyneutrino@users.noreply.github.com> - 0.1.2-1
- Shows what controls each setting, and has a compatibility report

* Wed Dec 23 2026 spicyneutrino <107169289+spicyneutrino@users.noreply.github.com> - 0.1.1-1
- New logo, and fixes for limits, lighting and removal

* Wed Dec 23 2026 spicyneutrino <107169289+spicyneutrino@users.noreply.github.com> - 0.1.0-1
- First package
