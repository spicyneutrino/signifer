<img src="assets/icon.svg" width="64" height="64" alt="">

# legion-controls

Created in [T3 Code](https://t3.codes).

A GNOME app for the Lenovo Legion 5 16IRX9, with a small background service that does the work.
Animations keep playing after you close the window.

| Page | What it does |
|---|---|
| Home | Shows battery, power draw, CPU temperature, fan speed and whether the NVIDIA GPU is awake |
| Keyboard | Sets the four lighting zones, built-in effects and animations |
| Battery | Turns the charge limit on or off; shows level, health and cycles |
| Performance | Switches between the three power modes |

Animations pause while the laptop is on battery, idle or locked. You can turn off the battery pause.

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
Files go in `~/.local/share`, and the service starts each time you log in.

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
The power mode, charge limit and keyboard colors stay as you last set them.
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
