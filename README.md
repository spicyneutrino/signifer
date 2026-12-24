<img src="assets/icon.svg" width="64" height="64" alt="">

# Signifer

Controls the keyboard lighting, power modes, battery and cooling of Lenovo Legion laptops on Linux. It is a GNOME app with a
small background service that does the work.
Animations, cooling and rules keep working after you close the window.

## Does it work on your laptop?

Made for and tested on one laptop: the Legion 5 16IRX9, machine type **83DG**, with Bluefin 45. Check yours with:

```sh
cat /sys/class/dmi/id/product_name
```

On other Legion, LOQ and IdeaPad Gaming laptops the app shows what it finds and says what is missing. Nobody has
tried it on one yet, so [reports are welcome](https://github.com/spicyneutrino/signifer/issues/new?template=laptop.yml).

## Install

Download the source code from the [latest release](https://github.com/spicyneutrino/signifer/releases/latest) and
unpack it. In that folder, as your normal user:

```sh
packaging/install.sh
```

Then open **Signifer** from the app grid. It needs a few [system packages](#what-it-needs).
To upgrade, use [Updates](#updates) in the main menu, or run the same command in
the folder of a newer version.
Files go in `~/.local/share` and `~/.local/bin`, and the service starts each time you log in.

There are also [packages](#as-a-package) for Fedora, Debian, Ubuntu and Arch.

## What it does

![The Keyboard page, with the four zones lit in blue, dark blue, teal and green by the Aurora animation](assets/screenshots/keyboard.png)

| Home | Scenes |
|---|---|
| ![The Home page, with a suggestion, four scenes, and battery, temperature and fan readings](assets/screenshots/home.png) | ![The Scenes page, with the list of scenes and the rules that apply them](assets/screenshots/scenes.png) |

| Battery | Power |
|---|---|
| ![The Battery page, with the time left, the charge limit, battery health, the last 24 hours and what each sleep used](assets/screenshots/battery.png) | ![The Power page, with three power modes, Smart Cooling, the refresh rate and the CPU temperature of the last 24 hours](assets/screenshots/power.png) |

The pictures show simulated hardware.

| Page | What it does |
|---|---|
| Home | Applies scenes, suggests fixes, and shows battery, power draw, temperature, fan and NVIDIA GPU |
| Keyboard | Sets the four lighting zones, built-in effects and animations. Point at one to see it move before you choose it. You can make your own |
| Battery | Turns the charge limit on or off, or charges to full once; shows the time left or until charged, the last day, health, cycles and what each sleep used |
| Power | Switches power mode and refresh rate; Smart Cooling; shows the CPU temperature since you logged in |
| Scenes | Edits scenes, the rules that apply them, and keyboard alerts. A scene can include your own CPU and GPU limits |

The main menu has two games. In **Snake** the snake moves from key to key on the picture of the keyboard. The real
one has only four lights, so each shows a mix of what is on its keys. **Light Chase** is on the real keyboard alone:
press any key in the part that lights up before the light fades. Your lighting comes back when you close the game. If you never
chose one in Signifer, the keyboard turns plain white, because the app cannot read what it showed before.

The keyboard's blue light is weak, so plain white looks yellow and orange leans to yellow. **Keyboard Color
Calibration** corrects that, and is on from the start. White is then less bright. No two keyboards are quite alike,
so you can adjust it. It cannot change the colors of Color Cycle and the two waves, because the keyboard makes those
itself. The first values come from [Keyboard Konf](https://github.com/addVICEdev/Keyboard-Konf), found by eye on another 83DG.

Animations stop on battery, and the keyboard goes dark until you plug in. **Play on Battery This Time**, on the Keyboard
page, plays them until then, and **Stop Animations on Battery** changes it for good. Effects stay on, except
Color Cycle and the waves at the darkest levels, which the app animates. Animations also hold still while the laptop is
idle or locked, except Music, which keeps going while it is idle.

**Turn Off Light While Away**, on the Keyboard page, turns the light off when the screen locks and, on GNOME, after
2 minutes without input. Your lighting comes back when you return. Alerts still show. Music does not turn off after
those 2 minutes, only when the screen locks.
If you changed the light with Fn+Space, that choice is lost, because the app cannot read it from the keyboard.

Noticing idle needs GNOME, and noticing the lock needs GNOME or KDE.
Temperature follows the CPU. Music follows the sound the laptop plays, not the microphone, and needs
`pw-record` from PipeWire.

The Ripples, Paint, Typing Heat, Bounce and Wake Up follow where you type, and need [one more step](#lighting-that-follows-your-typing).
Auto Ripple sends light out if the keyboard was dark when you chose it, and darkness over your colors if it was lit.

## What it needs

| Part | What it needs |
|---|---|
| Keyboard lighting | A four-zone keyboard: USB `048d:` and `c955`, `c963`, `c965`, `c973`, `c975`, `c983`, `c984`, `c985`, `c993`, `c994` or `c995`. Only `c994` has been tested on a real laptop. The others are listed by [L5P-Keyboard-RGB](https://github.com/4JX/L5P-Keyboard-RGB) with the same message |
| Lighting that follows typing | Keyboard `c994` |
| Power modes | TuneD with `tuned-ppd`, or power-profiles-daemon |
| Smart Cooling | TuneD. Tested only with the Intel CPU of the 83DG |
| Charge limit | A battery that supports it, and UPower that does too. Works with 1.91.5 on the 83DG; the 1.90.9 of Debian 13 is too old |
| Refresh rate | GNOME |
| Advanced settings | Machine type 83DG, because wrong power limits are not safe |

The oldest versions it was tested with are those of Debian 13: Python 3.13, PyGObject 3.50, GTK 4.18 and
libadwaita 1.7. Older libadwaita cannot work, so Ubuntu 24.04 is not supported. The tests pass on Fedora 45,
Ubuntu 26.04, Debian 13 and Arch, with these packages:

| System | Packages |
|---|---|
| Fedora | `python3-gobject gobject-introspection gtk4 libadwaita` |
| Ubuntu, Debian | `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 librsvg2-common` |
| Arch | `python-gobject gtk4 libadwaita` |
| openSUSE Tumbleweed | `python3-gobject python3-gobject-Gdk typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 librsvg` |

On openSUSE only the installer and the window were tried, with simulated hardware.

While an animation runs, it replaces anything you choose with Fn+Space.

## More ways to install, and extras

### As a package

A package installs Signifer for every account. All of them were tried in containers with simulated hardware, not on
a laptop. On Fedora, Debian and Ubuntu, new versions come with your system updates.

**Fedora 44 and 45:** from [Fedora COPR](https://copr.fedorainfracloud.org/coprs/spicyneutrino/signifer/), which builds
and signs it. It has not been tried with `rpm-ostree`.

```sh
sudo dnf copr enable spicyneutrino/signifer
sudo dnf install signifer
```

**Debian 13 and Ubuntu 26.04:** from the [openSUSE Build Service](https://build.opensuse.org/package/show/home:spicyneutrino/signifer),
which builds and signs it. On Ubuntu, use `xUbuntu_26.04` in the first line instead of `Debian_13`.

```sh
repo=https://download.opensuse.org/repositories/home:/spicyneutrino/Debian_13
sudo wget -O /etc/apt/keyrings/signifer.asc $repo/Release.key
echo "deb [signed-by=/etc/apt/keyrings/signifer.asc] $repo/ /" | sudo tee /etc/apt/sources.list.d/signifer.list
sudo apt update
sudo apt install signifer
```

The charge limit needs a newer UPower than the one in Debian 13.

**Arch:** in the unpacked source code of 0.2.0 or newer, as your normal user. It is not in the AUR, so to upgrade,
do the same with the newer version.

```sh
cd packaging
makepkg -si
```

With any package:

- It includes the keyboard's udev rule, the Smart Cooling profiles and the Quick Settings extension, which each user
  still turns on. Advanced settings and the typing reader still need their setup scripts, which are in
  `/usr/share/signifer`. Run those with `--remove` before you remove the package.
- A copy from `packaging/install.sh` wins over the package. Remove it first with `packaging/uninstall.sh`, which keeps
  your settings.
- Opening the window starts the service. To start it at each login, run `systemctl --user enable --now signifer`.
  Undo that with `disable` before you remove the package.
- Turn off your rules and **Charge to Full Once** before you remove the package, because removing it does not undo what they
  changed. It keeps your settings in `~/.config/signifer`.

### Updates

Signifer updates itself, so you download it only once. When there is a new version, Home shows **Update**. That button
installs it and reopens Signifer, or leaves that to you if you closed the window or have a scene or another dialog open.
Press the row itself to see what changed.

Home asks once whether to check for updates every day. You can also press **Check for Updates** under **Updates** in the
main menu, and change the daily check there or let new versions install by themselves. Until you turn on the check or
press the button, Signifer never connects to the internet.

- This works for a copy made with `packaging/install.sh`. A copy from a package has to be updated the way you installed it.
- An update is installed only if it has a valid signature from Signifer's maker for exactly that version. Checking it
  needs `ssh-keygen`, from the package `openssh` on Fedora and Arch and `openssh-client` on Ubuntu and Debian. The text
  about what changed comes from GitHub and is not signed.
- To go back to a version before 0.2.0, uninstall first, with the `packaging/uninstall.sh` of the version you have. Older
  versions do not know about the daily check, and would leave it behind.
- The parts you set up with `sudo` are never updated for you. When one is out of date, Home shows the command.
- [Privacy and access](#privacy-and-access) says what GitHub learns.

### Keyboard shortcuts and scripts

In the window, Ctrl+1 to Ctrl+5 open the pages, Ctrl+W closes the open dialog or the window, and Ctrl+Q quits.

The `signifer` command does some of what the window does:

```sh
signifer status             # mode, charge limit, lighting, CPU temperature and active rule
signifer scene              # list your scenes
signifer scene gaming       # apply one, by its id or name
signifer mode performance   # or balanced, or power-saver
signifer light toggle       # or on, or off
signifer cooling on         # or off
signifer report             # what this laptop has and what Signifer found, to share
```

For example, to switch the keyboard light with a key: open **Settings > Keyboard > View and Customize
Shortcuts > Custom Shortcuts**, add a shortcut, and enter this command with your own user name:

```
/home/you/.local/bin/signifer light toggle
```

Holding the keys down switches the light or the mode only once. If a command fails, it says why and its exit code is not zero.

### Scenes in Quick Settings

On GNOME, your scenes can also be in the Quick Settings menu at the top right of the screen. The installer copies a
small [extension](packaging/shell-extension) for that, but does not turn it on. Log out and in once, then run:

```sh
gnome-extensions enable signifer@spicyneutrino.github.io
```

It has been tested on GNOME 51. For GNOME 49 and 50, only the code it relies on was checked.

### Smart Cooling

Smart Cooling eases the CPU off when it stays hot, then returns to your power mode. On a Legion 5 16IRX9 in light
use, the CPU was at 83 °C in Performance, and at 59 °C with Smart Cooling. It needs two
[TuneD profiles](packaging/tuned), which you install once as administrator:

```sh
sudo packaging/setup-cooling.sh
```

That runs a script from this folder as administrator, so read
[setup-cooling.sh](packaging/setup-cooling.sh) and the two profiles first. It only copies those two
files to `/etc/tuned/profiles`. Any program running as you could change files in this folder, so check
them again before you run it later: `git status packaging` lists changes. The window shows the
command for the installed copy in `~/.local/share/signifer`, which `git status` does not check.

Then turn it on in the Power page. It pauses for 10 minutes when you change the mode outside Signifer, for example with Fn+Q.
The laptop's own temperature protection always stays in charge.

### Advanced settings

Optional: Max Power, your own CPU and GPU limits, fast charging, Fn lock and USB charging. Only root can
change these, so a small [helper](packaging/signifer-helper) does it. Read it, then install it once:

```sh
sudo packaging/setup-advanced.sh
```

Each change asks for your password. The helper accepts only these settings, and only values the laptop
allows. Max Power and your own limits need the charger, and end when you unplug or choose a normal power
mode. A rule leaves them on, and sets only the rest of its scene.
**Reset Everything Here** in the window puts all of them back.

A scene can include your CPU and GPU limits. Set them in Advanced Settings, then edit the scene and turn on
**Use My CPU and GPU Limits**. When you pick the scene, it asks for your password, unless those limits are already
in use. A rule never asks, so it applies the scene without them. If the limits cannot be set, the rest of the scene
still applies.

There are no fan curves: the standard kernel does not support them on this laptop.

### Lighting that follows your typing

Something has to read the keyboard for this, so it is a small separate [reader](packaging/typing), not the app.
Read it, then install it once:

```sh
sudo packaging/setup-typing.sh
```

What keeps it from being a keylogger:

- It sends one byte at most every 0.6 seconds: which quarter of the keyboard, and one of four typing speeds.
  Connecting again, or several times at once, gets no more.
  It never sends, stores or logs a key.
- For the number row it sends a random quarter, so it cannot help anyone guess a PIN.
- The app connects only while such a lighting shows, and disconnects when the screen locks on GNOME or KDE, or when
  they do not say whether it is locked. Other desktops do not tell the app about the lock.
  `journalctl -u signifer-typing` lists every time the reader ran.
- Only your user can connect. It runs without root, network or access to your files, and only root can change it.

What it still gives away: any program running as you could connect too, even while the screen is locked. It would
learn when you type, also from the colors of the lighting, and, if you type slower than one key in 0.6 seconds, roughly where each letter is.

It cannot protect you from other programs. Bluefin lets every program you run read raw key presses, through
`/usr/lib/udev/rules.d/92-viia.rules`. This closes that for the built-in keyboard only, so the lighting, game
controllers and other keyboards keep working. Programs, also those of other accounts on
the laptop, can still set the lighting. They cannot read key
presses from it, but may be able to tell that a key was pressed. Restart the laptop once afterwards, because programs
that already had the keyboard open keep their access.
The raw access of other keyboards stays open. This has been checked only on the Legion 5 16IRX9 (`c994`); on other
models the keys may be on a device it does not cover:

```sh
sudo packaging/setup-typing.sh --private
```

Programs that also read from this keyboard, such as OpenRGB, may no longer be able to control its lighting then. `--shared` undoes that, and `--remove` removes the reader.

### If power modes stop changing

TuneD, the system's power mode service, crashes after roughly 85 to 100 mode changes. The app tells you within
a minute. Restart the laptop, or run `sudo systemctl restart tuned`.

### If the keyboard is not writable

The installer tells you when your user cannot write to the keyboard.
These commands add a [udev rule](packaging/70-signifer.rules) that lets programs, also those of other accounts on
the laptop, set the lighting. They cannot read key presses. Linux still lets them ask the keyboard for its last
report, which the Legion 5 16IRX9 (`c994`) refuses. Other models have not been checked:

```sh
sudo install -m 644 packaging/70-signifer.rules /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=hidraw
```

## Uninstall

If you installed a [package](#as-a-package), remove it with your package manager. Otherwise, in the unpacked source code of
the version you have:

```sh
packaging/uninstall.sh
```

This keeps your settings in `~/.config/signifer`. Add `--purge` to delete them too.
Anything a rule, a full charge or Smart Cooling changed goes back first. The power mode, charge limit
and keyboard colors then stay as you last set them.
If something cannot go back, or your settings cannot be read, it keeps them, even with `--purge`.
To reset and remove the advanced settings, run `sudo packaging/setup-advanced.sh --remove`.
To remove the cooling profiles, run `sudo packaging/setup-cooling.sh --remove`.
If you added the udev rule, remove it with `sudo rm /etc/udev/rules.d/70-signifer.rules`.

## Development

To help, read [CONTRIBUTING.md](CONTRIBUTING.md) first.

Run the tests:

```sh
tests/run.sh
```

Try the app with simulated hardware. Stop the installed service first, because only one copy can run:

```sh
systemctl --user stop signifer
/usr/bin/python3 -m signifer.service --fake
/usr/bin/python3 -m signifer.ui    # in a second terminal
```

`packaging/install.sh --no-start` copies the files without starting the service.
If something goes wrong, read the log with `journalctl --user -u signifer`.

### Building an RPM

[signifer.spec](packaging/signifer.spec) builds the package for Fedora 45, as a normal user:

```sh
sudo dnf install rpm-build rpmdevtools
sudo dnf builddep packaging/signifer.spec
rpmdev-setuptree
git archive --prefix=signifer-0.3.1/ -o ~/rpmbuild/SOURCES/signifer-0.3.1.tar.gz HEAD
rpmbuild -ba packaging/signifer.spec
```

### Making a release

Installed copies update only from releases with a signed `signifer-X.Y.Z.tar.gz`. The key that signs them is not in this
repository. Its public half is `KEY` in [update.py](signifer/update.py).

1. Set the new version in `signifer/__init__.py`, in `packaging/signifer.spec`, `packaging/PKGBUILD` and the store page
   (`packaging/*.metainfo.xml`), and in the commands above. Merge that.
2. In an up-to-date and clean checkout of `main`, make and sign the two files. This also checks them as an installed
   copy would:

   ```sh
   out=$(mktemp -d)
   packaging/release.sh /path/to/private-key "$out"
   ```

3. In the same terminal, write what changed in a file. The window shows it as plain text, without the signs for
   headings, bold and links, and only the first 10,000 characters. Then publish both files together with the release:

   ```sh
   gh release create vX.Y.Z --target "$(git rev-parse HEAD)" --title "Signifer X.Y.Z" --notes-file notes.md \
       "$out"/signifer-X.Y.Z.tar.gz "$out"/signifer-X.Y.Z.tar.gz.sig
   ```

Drafts, pre-releases and tags that are not exactly `vX.Y.Z` are not offered. Without both files, the window shows the version but cannot install it.

## Privacy and access

Signifer has no accounts or tracking. It connects to the internet only for [updates](#updates): when you press **Check for
Updates** or **Update**, and when you turn on automatic checks and once a day from then, with up to three
more tries 10 minutes apart when a check fails. Each time it asks GitHub (`api.github.com`, `github.com` and the servers
GitHub sends downloads from) for the list of releases, and for the new version when it
installs one. GitHub sees your IP address and that the program is Signifer. Nothing about you or your laptop is sent, not
even the installed version. A copy from a package never connects.

- **What runs:** the window and the background service run as you, not as root. Advanced settings use a small root
  helper that runs once for each change, after your password.
- **What it stores:** your settings, scenes, rules and animations, and when your last 14 longer sleeps on battery began
  and ended. They are in `~/.config/signifer`, in a file only your account can read. `packaging/uninstall.sh --purge`
  deletes them. The result of the last update check and your choices about updates are in
  `~/.local/share/signifer`, until you uninstall.
  If you change Fn lock or USB charging in the advanced settings, how they were before is in `/var/lib/signifer`, until you reset them.
- **What it looks at:** hardware readings, and whether the screen is locked or you are away. With a game rule, it looks
  for running Steam games. While the NVIDIA GPU is awake, it can list your apps that have it open. It saves neither.
- **Music** lighting listens to what the laptop plays, not the microphone, and saves nothing.
- **Lighting that follows your typing** is optional, and [explained above](#lighting-that-follows-your-typing).
- **System log:** it shows when the typing reader ran and which advanced settings you changed. Uninstalling does not
  remove those entries.

Other programs running as you can control the app and read its settings. It cannot protect you from a harmful
program in your own account.

## No warranty

You use Signifer at your own risk. It comes without any warranty, and as far as the law allows, its author is not liable for
damage or lost data. Sections 15 and 16 of the [license](LICENSE) say this in full. Higher power limits make the laptop
hotter and louder.

## License

Copyright © 2026 spicyneutrino. [GPL-3.0-only](LICENSE).
The starting values for white come from Keyboard Konf, under the [MIT license](THIRD-PARTY-NOTICES).

This is an independent project. It is not made, supported or endorsed by Lenovo. Lenovo and Legion are trademarks of Lenovo.
