<h1 align="center"><img src="assets/icon.svg" width="96" height="96" alt=""><br>Signifer</h1>

<p align="center">Keyboard lighting, power modes, battery and cooling for Lenovo Legion laptops on Linux, in one GNOME app.</p>

<p align="center">
  <a href="#will-it-work-on-my-laptop">Will it work?</a> |
  <a href="#install">Install</a> |
  <a href="#update">Update</a> |
  <a href="#uninstall">Uninstall</a> |
  <a href="docs/guide.md">Guide</a>
</p>

![The Keyboard page: a picture of the keyboard with its four zones in blue, dark blue, teal and green, then the brightness and the effects](assets/screenshots/keyboard.png)

A small background service keeps animations and rules going after you close the window. Signifer has been tested on one
laptop only, the **Legion 5 16IRX9 (83DG)**.

## What it does

- **Keyboard:** color the four zones, pick an effect, or play an animation. You can also make your own.
- **Battery:** limit charging, charge to full just once, and see its health and what each sleep used.
- **Power:** switch the power mode and refresh rate. Smart Cooling eases the CPU off when it stays hot.
- **Scenes:** save your settings together. Apply them yourself, or let a rule do it, for example when a game starts.
- **Games:** play Snake and Light Chase on the keyboard's own lights.

<p align="center">
  <img src="assets/screenshots/home.png" width="400" align="top" alt="The Home page: a tip to save power, four scenes, and the battery, power draw, CPU temperature, fan and graphics card">
  <img src="assets/screenshots/battery.png" width="400" align="top" alt="The Battery page: time left, charge limit, health, the last 24 hours, and what each sleep used">
  <img src="assets/screenshots/power.png" width="400" align="top" alt="The Power page: three power modes, Smart Cooling, the refresh rate, and the CPU temperature of the last 24 hours">
  <img src="assets/screenshots/scenes.png" width="400" align="top" alt="The Scenes page: the scenes, the rules that apply them, and the keyboard alerts">
</p>

<p align="center"><sub>All screenshots show simulated hardware.</sub></p>

## Will it work on my laptop?

Check your model:

```sh
cat /sys/class/dmi/id/product_name
```

- **83DG:** yes. Signifer is made for this laptop, and was tested on it with Bluefin 45.
- **Another Legion, LOQ or IdeaPad Gaming:** maybe. Nobody has tried one yet. The app shows what it finds and says what is
  missing. Please [tell us how it goes](https://github.com/spicyneutrino/signifer/issues/new?template=laptop.yml).

The guide lists [what each feature needs](docs/guide.md#what-each-feature-needs).

## Install

| Your system | Use |
|---|---|
| Fedora 44 or 45 | [The Fedora package](#fedora) |
| Debian 13 or Ubuntu 26.04 | [The Debian and Ubuntu package](#debian-and-ubuntu) |
| Bluefin, Silverblue or another image-based system | [The installer](#bluefin-silverblue-and-other-systems) |
| Arch | [A package you build yourself](docs/guide.md#arch) |
| Something else | [The installer](#bluefin-silverblue-and-other-systems), if your system is new enough. Ubuntu 24.04 is too old |

You can also let [an AI agent](#with-an-ai-agent) do it. The packages were tried only in containers with simulated hardware,
not on a laptop.

### Fedora

```sh
sudo dnf copr enable spicyneutrino/signifer
sudo dnf install signifer
```

Then [start the service](#start-the-service).

### Debian and Ubuntu

```sh
# On Ubuntu 26.04, change Debian_13 in the next line to xUbuntu_26.04
repo=https://download.opensuse.org/repositories/home:/spicyneutrino/Debian_13
sudo wget -O /etc/apt/keyrings/signifer.asc $repo/Release.key
echo "deb [signed-by=/etc/apt/keyrings/signifer.asc] $repo/ /" | sudo tee /etc/apt/sources.list.d/signifer.list
sudo apt update
sudo apt install signifer
```

Then start the service, as below. On Debian 13, the charge limit does not work, because its UPower is too old.

### Start the service

After installing a package, run this as your normal user. Signifer then also starts at each login:

```sh
systemctl --user enable --now signifer
```

Packages also add a [rule](docs/guide.md#the-keyboard-is-not-writable) that lets every program, also those of other accounts,
set the keyboard lighting.

### Bluefin, Silverblue and other systems

You need Python 3.13, PyGObject 3.50, GTK 4.18 and libadwaita 1.7, or newer. Bluefin has them. For other systems, see the
[package names](docs/guide.md#system-packages).

1. Download `signifer-X.Y.Z.tar.gz` from the [latest release](https://github.com/spicyneutrino/signifer/releases/latest).
2. Unpack it in a folder you can keep, because uninstalling needs it.
3. In that folder, run this as your normal user, without `sudo`. It also starts the service:

   ```sh
   packaging/install.sh
   ```

### With an AI agent

Paste this into an agent that can run commands on your laptop:

```text
Install Signifer on this laptop. It controls the keyboard lighting, power modes,
battery and cooling of Lenovo Legion laptops.

1. Read both pages, and follow the Install section of the first:
   https://raw.githubusercontent.com/spicyneutrino/signifer/main/README.md
   https://raw.githubusercontent.com/spicyneutrino/signifer/main/docs/guide.md
2. Check /etc/os-release, /sys/class/dmi/id/product_name and whether Signifer is
   already installed. If my system is too old, stop and tell me, and do not try to
   get around that. If Signifer is installed, or the laptop is not an 83DG and so
   untested, tell me and ask before you go on.
3. Use the method the README gives for my system. On an image-based system, use
   packaging/install.sh from the latest release, without sudo, in a folder I can
   keep. Do not layer the package.
4. Before every sudo command, even a harmless test, show it, say what it does, and
   wait for my yes. Small updates that the package brings along are fine. Never ask
   for my password in the chat. If you cannot run sudo, ask me to run the command
   in my own terminal.
5. Do not run setup-cooling.sh, setup-advanced.sh or setup-typing.sh. They are
   optional. Only tell me what they add.
6. If you installed a package, start the service as the README says. Then run
   "signifer status" and "signifer report". If the command is not found, use
   ~/.local/bin/signifer. Tell me what works, what is missing and how to uninstall.
```

## Optional extras

Open **Signifer** from the app grid. These stay off until you set them up:

| Feature | What it adds |
|---|---|
| [Smart Cooling](docs/guide.md#smart-cooling) | Lowers CPU power when it stays hot |
| [Advanced settings](docs/guide.md#advanced-settings) | Max Power, CPU and GPU limits, fast charging, Fn lock and USB charging |
| [Typing lights](docs/guide.md#lighting-that-follows-your-typing) | Lighting that follows where you type |
| [Quick Settings](docs/guide.md#scenes-in-quick-settings) | Your scenes in the GNOME menu |

For scripts and keyboard shortcuts, there is a [`signifer` command](docs/guide.md#command-line).

## Update

- **`dnf` or `apt`:** new versions come with your system updates.
- **Installer:** press **Update** on the Home page when it appears. You choose whether Signifer
  [checks by itself](docs/guide.md#updates).
- **Arch:** [build the new version](docs/guide.md#arch).

## Uninstall

First [undo the extras and rules you turned on](docs/guide.md#before-you-uninstall). Then:

- **Package:** remove it with your package manager. Your settings stay in `~/.config/signifer`, which you can delete.
- **Installer:** run `packaging/uninstall.sh` in the unpacked folder. If you updated in the app or deleted the folder, first
  download [the release](https://github.com/spicyneutrino/signifer/releases) you have now, which `signifer report` shows.
  Your settings stay, unless you add `--purge`.

## Privacy

No accounts and no tracking. Signifer goes online only to update itself, and only if you allow it or press the button. The
app and its service run without root. See [what it stores and can access](docs/guide.md#privacy-and-access).

## Help and contributing

Something wrong? Try [troubleshooting](docs/guide.md#troubleshooting), then
[open an issue](https://github.com/spicyneutrino/signifer/issues). To help, start with [CONTRIBUTING.md](CONTRIBUTING.md) and
the [development notes](docs/development.md).

## License

Copyright © 2026 spicyneutrino. [GPL-3.0-only](LICENSE), without any warranty: you use Signifer at your own risk. The starting
values for white come from Keyboard Konf, under the [MIT license](THIRD-PARTY-NOTICES).

This is an independent project. It is not made, supported or endorsed by Lenovo. Lenovo and Legion are trademarks of Lenovo.
