<img src="assets/icon.svg" width="64" height="64" alt="">

# legion-controls

Created in [T3 Code](https://t3.codes).

A GNOME app for the Lenovo Legion 5 16IRX9, with a small background service that does the work.
Animations, cooling and rules keep working after you close the window.

| Page | What it does |
|---|---|
| Home | Applies scenes, suggests fixes, and shows battery, power draw, temperature, fan and NVIDIA GPU |
| Keyboard | Sets the four lighting zones, built-in effects and animations. You can make your own |
| Battery | Turns the charge limit on or off, or charges to full once; shows the time left or until charged, the last day, health, cycles and what each sleep used |
| Performance | Switches power mode and refresh rate; Smart Cooling; shows the CPU temperature since you logged in |
| Automation | Edits scenes, the rules that apply them, and keyboard alerts |

Animations pause while the laptop is on battery, idle or locked. You can turn off the battery pause.
Temperature follows the CPU. Music follows the sound the laptop plays, not the microphone, and needs
`pw-record` from PipeWire.

The Ripples, Paint, Typing Heat, Bounce and Wake Up follow where you type, and need [one more step](#lighting-that-follows-your-typing).
Auto Ripple sends light out if the keyboard was dark when you chose it, and darkness over your colors if it was lit.

## Supported laptop

Only the Legion 5 16IRX9, machine type **83DG**. Check yours with:

```sh
cat /sys/class/dmi/id/product_name
```

It is built for Bluefin 45, which already includes everything it needs. Other systems need GNOME,
Python 3 with PyGObject, GTK 4, libadwaita, UPower and a power profiles service.

While an animation runs, it replaces anything you choose with Fn+Space.

## Install or upgrade

From this folder, as your normal user:

```sh
packaging/install.sh
```

Then open **Legion Controls** from the app grid. Run the same command again to upgrade.
Files go in `~/.local/share` and `~/.local/bin`, and the service starts each time you log in.

### Keyboard shortcuts and scripts

The `legion-controls` command does some of what the window does:

```sh
legion-controls status             # mode, charge limit, lighting, CPU temperature and active rule
legion-controls scene              # list your scenes
legion-controls scene gaming       # apply one, by its id or name
legion-controls mode performance   # or balanced, or power-saver
legion-controls light toggle       # or on, or off
legion-controls cooling on         # or off
```

For example, to switch the keyboard light with a key: open **Settings > Keyboard > View and Customize
Shortcuts > Custom Shortcuts**, add a shortcut, and enter this command with your own user name:

```
/home/you/.local/bin/legion-controls light toggle
```

Holding the keys down switches the light or the mode only once. If a command fails, it says why and its exit code is not zero.

### Smart Cooling

Smart Cooling eases the CPU off when it stays hot, then returns to your power mode. It needs two
[TuneD profiles](packaging/tuned), which you install once as administrator:

```sh
sudo packaging/setup-cooling.sh
```

That runs a script from this folder as administrator, so read
[setup-cooling.sh](packaging/setup-cooling.sh) and the two profiles first. It only copies those two
files to `/etc/tuned/profiles`. Any program running as you could change files in this folder, so check
them again before you run it later: `git status packaging` lists changes.

Then turn it on in the Performance page. It pauses for 10 minutes when you change the mode yourself.
The laptop's own temperature protection always stays in charge.

### Advanced settings

Optional: Max Power, your own CPU and GPU limits, fast charging, Fn lock and USB charging. Only root can
change these, so a small [helper](packaging/legion-controls-helper) does it. Read it, then install it once:

```sh
sudo packaging/setup-advanced.sh
```

Each change asks for your password. The helper accepts only these settings, and only values the laptop
allows. Max Power and your own limits need the charger, and end when you unplug or choose a normal power
mode. **Reset Everything Here** in the window puts all of them back.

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
  It never sends, stores or logs a key. That is far too little to work out what you typed.
- It runs only while such a lighting shows, and stops when the screen locks. `journalctl -u legion-controls-typing`
  lists every time it ran.
- Only your user can connect. It runs without root, network or access to your files, and only root can change it.

It cannot protect you from other programs. Bluefin lets every program you run read raw key presses, through
`/usr/lib/udev/rules.d/92-viia.rules`. This closes that for the built-in keyboard only, so the lighting, game
controllers and other keyboards keep working. Programs can still set the lighting, but not read from it.
The raw access of other keyboards stays open:

```sh
sudo packaging/setup-typing.sh --private
```

`--shared` undoes that, and `--remove` removes the reader.

### If power modes stop changing

TuneD, the system's power mode service, crashes after roughly 85 to 100 mode changes. The app tells you within
a minute. Restart the laptop, or run `sudo systemctl restart tuned`.

### If the keyboard is not writable

The installer tells you when your user cannot write to the keyboard (USB `048d:c994`).
These commands add a [udev rule](packaging/70-legion-controls.rules) that gives access to
whoever is logged in at the laptop:

```sh
sudo install -m 644 packaging/70-legion-controls.rules /etc/udev/rules.d/
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=hidraw
```

## Uninstall

```sh
packaging/uninstall.sh
```

This keeps your settings in `~/.config/legion-controls`. Add `--purge` to delete them too.
Anything a rule, a full charge or Smart Cooling changed goes back first. The power mode, charge limit
and keyboard colors then stay as you last set them.
To reset and remove the advanced settings, run `sudo packaging/setup-advanced.sh --remove`.
To remove the cooling profiles, run `sudo packaging/setup-cooling.sh --remove`.
If you added the udev rule, remove it with `sudo rm /etc/udev/rules.d/70-legion-controls.rules`.

## Development

Run the tests:

```sh
/usr/bin/python3 -m unittest
```

Try the app with simulated hardware. Stop the installed service first, because only one copy can run:

```sh
systemctl --user stop legion-controls
/usr/bin/python3 -m legion_controls.service --fake
/usr/bin/python3 -m legion_controls.ui    # in a second terminal
```

`packaging/install.sh --no-start` copies the files without starting the service.
If something goes wrong, read the log with `journalctl --user -u legion-controls`.

## License

[GPL-3.0-only](LICENSE). It comes with no warranty.

This is an independent project. It is not made, supported or endorsed by Lenovo. Lenovo and Legion are trademarks of Lenovo.
