# Signifer guide

The details behind the [README](../README.md).

- **Setup:** [what each feature needs](#what-each-feature-needs), [system packages](#system-packages), [installing](#installing),
  [updates](#updates), [before you uninstall](#before-you-uninstall)
- **Everyday use:** [keyboard lighting](#keyboard-lighting), [games](#games), [command line](#command-line),
  [Quick Settings](#scenes-in-quick-settings)
- **Optional extras:** [running the setup scripts](#running-the-setup-scripts), [Smart Cooling](#smart-cooling), [advanced settings](#advanced-settings),
  [typing lights](#lighting-that-follows-your-typing)
- **Reference:** [troubleshooting](#troubleshooting), [privacy and access](#privacy-and-access), [no warranty](#no-warranty)

## What each feature needs

| Feature | What it needs |
|---|---|
| Keyboard lighting | A four-zone keyboard: USB `048d:` and `c955`, `c963`, `c965`, `c973`, `c975`, `c983`, `c984`, `c985`, `c993`, `c994` or `c995`. Only `c994` has been tested on a real laptop. [L5P-Keyboard-RGB](https://github.com/4JX/L5P-Keyboard-RGB) lists the others with the same message |
| Lighting that follows typing | Keyboard `c994` |
| Power modes | TuneD with `tuned-ppd`, or power-profiles-daemon |
| Smart Cooling | TuneD. Tested only with the Intel CPU of the 83DG |
| Charge limit | A battery and a UPower that support it. UPower 1.91.5 works on the 83DG. The 1.90.9 of Debian 13 is too old |
| Refresh rate | GNOME |
| Music lighting | `pw-record` from PipeWire |
| Advanced settings | Machine type 83DG, because wrong power limits are not safe |

There are no fan curves, because the standard kernel does not support them on this laptop.

## System packages

Packages from `dnf`, `apt` and `makepkg` bring what they need. For `packaging/install.sh`, install these first:

| System | Packages |
|---|---|
| Fedora | `python3-gobject gobject-introspection gtk4 libadwaita` |
| Debian, Ubuntu | `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 librsvg2-common` |
| Arch | `python-gobject gtk4 libadwaita` |
| openSUSE Tumbleweed | `python3-gobject python3-gobject-Gdk typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1 librsvg` |

The tests pass on Fedora 45, Ubuntu 26.04, Debian 13 and Arch. On openSUSE, only the installer and the window were tried.
Ubuntu 24.04 is not supported, because its libadwaita is too old. Bluefin already has these packages.

## Installing

`packaging/install.sh` installs for your user only, in `~/.local/share` and `~/.local/bin`. The service starts at each login.

A package installs for every account:

- Fedora packages come from [COPR](https://copr.fedorainfracloud.org/coprs/spicyneutrino/signifer/). Debian and Ubuntu
  packages come from the [openSUSE Build Service](https://build.opensuse.org/package/show/home:spicyneutrino/signifer). Both
  services build and sign them.
- The packages were tried in containers with simulated hardware, not on a laptop. The Fedora one has not been tried with
  `rpm-ostree`.
- Opening the window starts the service. To start it at each login, run `systemctl --user enable --now signifer`.
- A copy from `packaging/install.sh` wins over the package. Remove that copy first with `packaging/uninstall.sh`, which
  keeps your settings.
- The Smart Cooling profiles and the Quick Settings extension are included, and each user still turns them on.
- The [keyboard's udev rule](#the-keyboard-is-not-writable) is included too. It lets every program, also those of other
  accounts, set the lighting.

### Arch

Signifer is not in the AUR. Unpack the [latest release](https://github.com/spicyneutrino/signifer/releases/latest) and build
the package in that folder, as your normal user. Do the same to upgrade:

```sh
cd packaging
makepkg -si
systemctl --user enable --now signifer   # start it at each login
```

## Updates

This is for copies made with `packaging/install.sh`. Packages never go online by themselves: `dnf` and `apt`
update them with your system, and on Arch you build the new version.

When there is a new version, Home shows **Update**. Press the row to see what changed, or the button to install it. Signifer
then reopens, unless you closed the window or have a dialog open.

Home asks once whether to check every day. You can change that under **Updates** in the main menu, check there by hand, or
let new versions install by themselves.

- An update installs only if it has a valid signature from Signifer's maker for exactly that version. Checking it needs
  `ssh-keygen`, from `openssh` on Fedora and Arch or `openssh-client` on Debian and Ubuntu. The text about what changed is
  not signed.
- Parts you set up with `sudo` are never updated for you. When one is out of date, Home shows the command.
- To go back to a version before 0.2.0, first run `packaging/uninstall.sh` from the version you have.

## Before you uninstall

Undo the parts you set up. With a package or after an update in the app, use the
[other path](#running-the-setup-scripts) instead of `packaging/`.

| If you set up | Run |
|---|---|
| Advanced settings | `sudo packaging/setup-advanced.sh --remove`, which also resets them |
| Typing lights | `sudo packaging/setup-typing.sh --remove` |
| The private keyboard (`--private`) | `sudo packaging/setup-typing.sh --shared`, then the same with `--remove`, because `--private` also installed the reader |
| Smart Cooling, without a package | Turn it off on the Power page first, so your power mode comes back. Then `sudo packaging/setup-cooling.sh --remove` |
| The udev rule, by hand | `sudo rm /etc/udev/rules.d/70-signifer.rules` |
| Start at login, with a package | `systemctl --user disable signifer` |

**With a package,** also turn off your rules and **Charge to Full Once** first. Removing the package does not undo what they
changed.

**With `packaging/uninstall.sh`,** anything a rule, a full charge or Smart Cooling changed goes back first. The power mode,
charge limit and keyboard colors then stay as you last set them. If something cannot go back, or your settings cannot be
read, the script keeps your settings, even with `--purge`.

## Keyboard lighting

**On battery,** animations stop and the keyboard goes dark until you plug in. **Play on Battery This Time** plays them until
then, and **Stop Animations on Battery** changes it for good. Effects stay on, except Color Cycle and the waves at the darkest
levels, which the app animates.

**While you are away,** animations hold still when the laptop is idle or locked. Music keeps going while it is idle. **Turn
Off Light While Away** turns the light off when the screen locks and, on GNOME, after 2 minutes without input. Music turns
off only at the lock, and alerts still show. Noticing idle needs GNOME. Noticing the lock needs GNOME or KDE.

**With Fn+Space,** a running animation replaces what you choose. The app cannot read that choice from the keyboard, so
turning the light off while away loses it.

**White looks yellow** on this keyboard, because its blue light is weak. **Keyboard Color Calibration** corrects that and is on
from the start, which makes white less bright. No two keyboards are alike, so you can adjust it. It does not reach Color
Cycle and the two waves, which the keyboard makes itself. The first values come from
[Keyboard Konf](https://github.com/addVICEdev/Keyboard-Konf), found by eye on another 83DG.

**Some animations react.** Temperature follows the CPU. Music follows the sound the laptop plays, not the microphone.
Ripples, Paint, Typing Heat, Bounce and Wake Up follow where you type, and need
[one more step](#lighting-that-follows-your-typing). Auto Ripple sends out light if the keyboard was dark when you chose it,
and darkness over your colors if it was lit.

## Games

Both are in the main menu.

- **Snake** moves from key to key on the picture of the keyboard. The real keyboard has only four lights, so each shows a
  mix of what is on its keys.
- **Light Chase** is on the real keyboard alone. Press any key in the part that lights up before the light fades.

Your lighting comes back when you close the game. If you never chose one in Signifer, the keyboard turns plain white, because
the app cannot read what it showed before.

## Command line

```sh
signifer status             # mode, charge limit, lighting, CPU temperature and active rule
signifer scene              # list your scenes
signifer scene gaming       # apply one, by its id or name
signifer mode performance   # or balanced, or power-saver
signifer light toggle       # or on, or off
signifer cooling on         # or off
signifer report             # what this laptop has and what Signifer found, to share
```

If a command fails, it says why and its exit code is not zero.

To switch the light with a key, open **Settings > Keyboard > View and Customize Shortcuts > Custom Shortcuts** in GNOME and
add this command. Use the full path, which `command -v signifer` prints:

```
/home/you/.local/bin/signifer light toggle
```

In the window, Ctrl+1 to Ctrl+5 open the pages, Ctrl+W closes the dialog or the window, and Ctrl+Q quits.

## Scenes in Quick Settings

On GNOME, your scenes can be in the menu at the top right of the screen. Log out and in once after installing, then turn on
the [extension](../packaging/shell-extension):

```sh
gnome-extensions enable signifer@spicyneutrino.github.io
```

It has been tested on GNOME 51. For GNOME 49 and 50, only the code it relies on was checked.

## Running the setup scripts

Smart Cooling, advanced settings and typing lights each have a setup script that runs as administrator. The commands below are
for the unpacked folder. Use another path instead of `packaging/` in two cases:

- **With a package:** `/usr/share/signifer/`
- **After an update in the app:** `~/.local/share/signifer/`, because the unpacked folder is older

Read a script before you run it. Any program running as you could change files in your home folder, so check again if you run
it later. In a git checkout, `git status packaging` lists changes. It does not check `~/.local/share/signifer`.

## Smart Cooling

Smart Cooling eases the CPU off when it stays hot, then returns to your power mode. On a Legion 5 16IRX9 in light use, the CPU
was at 83 °C in Performance, and at 59 °C with Smart Cooling.

It needs two [TuneD profiles](../packaging/tuned). Packages include them. Otherwise, read
[setup-cooling.sh](../packaging/setup-cooling.sh) and the profiles, then run this once:

```sh
sudo packaging/setup-cooling.sh
```

It only copies those two files to `/etc/tuned/profiles`.

Then turn on Smart Cooling on the Power page. It pauses for 10 minutes when you change the mode outside Signifer, for example
with Fn+Q. The laptop's own temperature protection always stays in charge.

## Advanced settings

Max Power, your own CPU and GPU limits, fast charging, Fn lock and USB charging. Only root can change these, so a small
[helper](../packaging/signifer-helper) does it. Read it, then [install it once](#running-the-setup-scripts):

```sh
sudo packaging/setup-advanced.sh
```

- Each change asks for your password. The helper accepts only these settings, and only values the laptop allows.
- Max Power and your own limits need the charger. They end when you unplug or choose a normal power mode. A rule leaves
  them on, and sets only the rest of its scene.
- **Reset Everything Here** puts all of them back.

**In scenes:** set your limits in Advanced Settings, then edit the scene and turn on **Use My CPU and GPU Limits**. Picking the
scene asks for your password, unless those limits are already in use. If they cannot be set, the rest of the scene still
applies. A rule never asks, so it applies the scene without them.

## Lighting that follows your typing

Something has to read the keyboard for this. It is a small separate [reader](../packaging/typing), not the app. Read it, then
[install it once](#running-the-setup-scripts):

```sh
sudo packaging/setup-typing.sh
```

**What keeps it from being a keylogger:**

- It sends one byte at most every 0.6 seconds: which quarter of the keyboard, and one of four typing speeds. Connecting
  again, or several times at once, gets no more. It never sends, stores or logs a key.
- For the number row it sends a random quarter, so it cannot help anyone guess a PIN.
- The app connects only while such a lighting shows. It disconnects when the screen locks on GNOME or KDE, or when they do
  not say whether it is locked. Other desktops do not tell the app about the lock.
- Only your user can connect. The reader runs without root, network or access to your files, and only root can change it.
- `journalctl -u signifer-typing` lists every time it ran.

**What it still gives away:** any program running as you could connect too, even while the screen is locked. It would learn
when you type, also from the colors of the lighting. If you type slower than one key in 0.6 seconds, it would also learn
roughly where each letter is.

### Stop programs from reading raw key presses

Signifer's reader cannot protect you from other programs. Bluefin lets every program you run read raw key presses, through
`/usr/lib/udev/rules.d/92-viia.rules`. This command closes that for the built-in keyboard only, and also installs the
reader:

```sh
sudo packaging/setup-typing.sh --private
```

- Restart the laptop once afterwards, because programs that already had the keyboard open keep their access.
- The lighting, game controllers and other keyboards keep working. The raw access of other keyboards stays open.
- Programs, also those of other accounts, can still set the lighting. They cannot read key presses from it, but may be able
  to tell that a key was pressed.
- Programs that also read from this keyboard, such as OpenRGB, may no longer be able to control its lighting.
- It has been checked only on the Legion 5 16IRX9 (`c994`). On other models, the keys may be on a device it does not cover.

`--shared` undoes the protection. `--remove` removes the reader and keeps the protection.

## Troubleshooting

For a log, run `journalctl --user -u signifer`.

### Power modes stop changing

TuneD, the system's power mode service, crashes after roughly 85 to 100 mode changes. The app tells you within a minute.
Restart the laptop, or run `sudo systemctl restart tuned`.

### The keyboard is not writable

The installer tells you when your user cannot write to the keyboard. Packages already include the
[udev rule](../packaging/70-signifer.rules) that fixes it. Otherwise, add it yourself:

```sh
sudo install -m 644 packaging/70-signifer.rules /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=hidraw
```

It lets programs, also those of other accounts, set the lighting. They cannot read key presses. Linux still lets them ask the
keyboard for its last report, which the Legion 5 16IRX9 (`c994`) refuses. Other models have not been checked.

## Privacy and access

Signifer has no accounts or tracking.

**Internet:** it connects only for [updates](#updates): when you press **Check for Updates** or **Update**, and, if you turn on
automatic checks, then and once a day. A failed check gets up to three more tries, 10 minutes apart. It asks GitHub
(`api.github.com`, `github.com` and the servers GitHub sends downloads from) for the list of releases, and for the new
version when it installs one. GitHub sees your IP address and that the program is Signifer. Nothing about you or your laptop
is sent, not even the installed version. A copy from a package never connects.

**What runs:** the window and the service run as you, not as root. Advanced settings use a small root helper that runs once
for each change, after your password.

**What it stores:**

| Where | What | Until |
|---|---|---|
| `~/.config/signifer`, readable only by your account | Settings, scenes, rules, animations, and when your last 14 longer sleeps on battery began and ended | `packaging/uninstall.sh --purge`. With a package, delete the folder after removing it |
| `~/.local/share/signifer` | The last update check and your choices about updates | You uninstall |
| `/var/lib/signifer` | How Fn lock and USB charging were before you changed them | You reset them |
| The system log | When the typing reader ran, and which advanced settings you changed | The system clears it. Uninstalling does not |

**What it looks at:** hardware readings, and whether the screen is locked or you are away. With a game rule, it looks for
running Steam games. While the NVIDIA GPU is awake, it can list your apps that have it open. It saves neither. Music lighting
listens to what the laptop plays, not the microphone, and saves nothing.

**What it cannot stop:** other programs running as you can control the app and read its settings. It cannot protect you from
a harmful program in your own account.

## No warranty

You use Signifer at your own risk. It comes without any warranty, and as far as the law allows, its author is not liable for
damage or lost data. Sections 15 and 16 of the [license](../LICENSE) say this in full. Higher power limits make the laptop
hotter and louder.
