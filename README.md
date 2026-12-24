<img src="assets/icon.svg" width="64" height="64" alt="">

# Signifer

Keyboard lighting, power modes, battery and cooling for Lenovo Legion laptops on Linux. Signifer is a GNOME app with a
small background service, so animations and rules keep working after you close the window.

![The Keyboard page, with the four zones lit in blue, dark blue, teal and green by the Aurora animation](assets/screenshots/keyboard.png)

## What it does

- **Keyboard:** colors for the four zones, built-in effects, and animations you can preview, edit or make yourself.
- **Battery:** a charge limit, a one-time full charge, battery health, and what each sleep used.
- **Power:** power modes, refresh rate, and Smart Cooling, which eases the CPU off when it stays hot.
- **Scenes:** save settings together, and switch between them by hand or with rules.
- **Games:** Snake and Light Chase, played on the keyboard's own lights.

<details>
<summary>More screenshots</summary>

The pictures show simulated hardware.

![The Home page, with a suggestion, four scenes, and battery, temperature and fan readings](assets/screenshots/home.png)
![The Battery page, with the time left, the charge limit, battery health, the last 24 hours and what each sleep used](assets/screenshots/battery.png)
![The Power page, with three power modes, Smart Cooling, the refresh rate and the CPU temperature of the last 24 hours](assets/screenshots/power.png)
![The Scenes page, with the list of scenes and the rules that apply them](assets/screenshots/scenes.png)

</details>

## Will it work on my laptop?

Signifer is made for and tested on one laptop, the **Legion 5 16IRX9 (83DG)**, with Bluefin 45. To see your model, run
`cat /sys/class/dmi/id/product_name`.

On other Legion, LOQ and IdeaPad Gaming laptops, the app shows what it finds and says what is missing. Nobody has tried
one yet, so [please tell us](https://github.com/spicyneutrino/signifer/issues/new?template=laptop.yml) how it goes.
The guide lists [what each feature needs](docs/guide.md#what-each-feature-needs).

## Install

### Fedora 44 and 45

```sh
sudo dnf copr enable spicyneutrino/signifer
sudo dnf install signifer
```

Then [turn on the service](#after-installing-a-package). On Bluefin, Silverblue and other image-based systems, use
[the installer](#other-systems) instead.

### Debian 13 and Ubuntu 26.04

```sh
# On Ubuntu 26.04, change Debian_13 in the next line to xUbuntu_26.04
repo=https://download.opensuse.org/repositories/home:/spicyneutrino/Debian_13
sudo wget -O /etc/apt/keyrings/signifer.asc $repo/Release.key
echo "deb [signed-by=/etc/apt/keyrings/signifer.asc] $repo/ /" | sudo tee /etc/apt/sources.list.d/signifer.list
sudo apt update
sudo apt install signifer
```

Then [turn on the service](#after-installing-a-package). On Debian 13, the charge limit does not work, because its UPower is
too old.

### After installing a package

Run this as your normal user, so Signifer also starts at each login:

```sh
systemctl --user enable --now signifer
```

Packages also add a [rule](docs/guide.md#the-keyboard-is-not-writable) that lets every program, also those of other accounts,
set the keyboard lighting.

### Other systems

You need Python 3.13, PyGObject 3.50, GTK 4.18 and libadwaita 1.7, or newer. The guide has the
[package names](docs/guide.md#system-packages). Ubuntu 24.04 is too old.

1. Download `signifer-X.Y.Z.tar.gz` from the [latest release](https://github.com/spicyneutrino/signifer/releases/latest) and
   unpack it. Keep the folder, because uninstalling needs it.
2. In that folder, run this as your normal user, without `sudo`:

   ```sh
   packaging/install.sh
   ```

On Arch, you can [build a package](docs/guide.md#arch) instead.

### With an AI agent

Paste this into a coding agent that can run commands on your laptop:

```text
Install Signifer on this laptop. It controls the keyboard lighting, power modes, battery and cooling of Lenovo
Legion laptops.

1. Read these two pages, and follow the Install section of the first:
   https://raw.githubusercontent.com/spicyneutrino/signifer/main/README.md
   https://raw.githubusercontent.com/spicyneutrino/signifer/main/docs/guide.md
2. Check /etc/os-release, /sys/class/dmi/id/product_name and whether Signifer is already installed. If my system
   is older than the README allows, stop and tell me. Do not upgrade Python or system libraries for this. If
   Signifer is installed, or the laptop is not an 83DG and so untested, tell me and ask before you go on.
3. Pick the method for my system. On an image-based system such as Bluefin or Silverblue, use packaging/install.sh
   from the latest release, and do not layer the package. Unpack it in a folder I can keep, and run it without sudo.
4. Show me every command that needs sudo, say what it does, and wait for my yes. If you cannot enter a password, ask
   me to run the command in my own terminal. Never ask me to paste my password into the chat.
5. Do not run the optional setup scripts (setup-cooling.sh, setup-advanced.sh, setup-typing.sh). Only tell me what
   they add.
6. After installing a package, turn on the service as the README says. Then run "signifer status" and "signifer
   report". If the command is not found, use ~/.local/bin/signifer. Tell me what works, what is missing and how to
   uninstall it.
```

## First steps

Open **Signifer** from the app grid. A few features stay off until you set them up:

| Feature | What it adds |
|---|---|
| [Smart Cooling](docs/guide.md#smart-cooling) | Lowers CPU power when it stays hot |
| [Advanced settings](docs/guide.md#advanced-settings) | Max Power, CPU and GPU limits, fast charging, Fn lock and USB charging |
| [Typing lights](docs/guide.md#lighting-that-follows-your-typing) | Lighting that follows where you type |
| [Quick Settings](docs/guide.md#scenes-in-quick-settings) | Your scenes in the GNOME menu |

There is also a [`signifer` command](docs/guide.md#command-line) for scripts and keyboard shortcuts.

## Update

- **Installed with `dnf` or `apt`:** new versions come with your system updates.
- **Built on Arch:** [build the package](docs/guide.md#arch) again from the new release.
- **Installed with `packaging/install.sh`:** press **Update** on the Home page when it appears. You choose whether
  Signifer [checks by itself](docs/guide.md#updates).

## Uninstall

1. Undo what you turned on. The guide has [the steps](docs/guide.md#before-you-uninstall), also for packages.
2. Use your package manager, or run `packaging/uninstall.sh` in the unpacked folder of the version you have, which
   `signifer report` shows. If you updated in the app or that folder is gone, download that
   [release](https://github.com/spicyneutrino/signifer/releases) again.

Your settings stay in `~/.config/signifer`. To delete them too, use `packaging/uninstall.sh --purge`, or delete that folder
after removing a package.

## Privacy

Signifer has no accounts and no tracking. It goes online only to update itself, and only after you allow it or press the
button. The app and its service run without root. The guide explains [what it stores and what it can
access](docs/guide.md#privacy-and-access).

## Help and contributing

- Something wrong? See [troubleshooting](docs/guide.md#troubleshooting) or
  [open an issue](https://github.com/spicyneutrino/signifer/issues).
- Want to help? Start with [CONTRIBUTING.md](CONTRIBUTING.md) and the [development notes](docs/development.md).

## License

Copyright © 2026 spicyneutrino. [GPL-3.0-only](LICENSE), without any warranty: you use Signifer at your own risk. The starting
values for white come from Keyboard Konf, under the [MIT license](THIRD-PARTY-NOTICES).

This is an independent project. It is not made, supported or endorsed by Lenovo. Lenovo and Legion are trademarks of Lenovo.
