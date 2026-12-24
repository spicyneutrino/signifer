# Signifer for coding agents

Signifer controls the keyboard lighting, power modes, battery and cooling of Lenovo Legion laptops on Linux. It is a
Python and GTK 4 app for people who are not experts, and it runs on hardware they paid for. A small, safe change
that is easy to understand beats a clever one.

Read [CONTRIBUTING.md](CONTRIBUTING.md) first. It applies to you and to the person you work for.

## Do not break the laptop

You may be running on a real Legion laptop, with Signifer in use.

- **Do not touch the installed app.** `~/.local/share/signifer`, `~/.config/signifer` and the `signifer` user service
  belong to the person. Use the simulated hardware instead: `/usr/bin/python3 -m signifer.service --fake` on a
  private D-Bus session, with `HOME`, `XDG_CONFIG_HOME` and `XDG_RUNTIME_DIR` set to a temporary folder.
- **Do not write to `/dev/hidraw*`,** or change limits or power modes, unless the person asks.
  TuneD crashes after about 85 mode changes.
- **Do not run `nvidia-smi` or open `/dev/nvidia*`.** That wakes the graphics chip and drains the battery.
- **Do not run the `setup-*.sh` scripts with `sudo`** unless the person asks.

## Rules a change must keep

- **At most three flashes a second,** in every animation, game and alert. More can cause seizures.
- **No guessed hardware values.** A keyboard message or power limit is only for models it was tried on.
- **Root does as little as possible.** The window and the service never run as root. `packaging/signifer-helper` checks
  everything it is given, because any program can call it.
- **The person's own choice wins.** What a rule, an alert or Smart Cooling changes must go back afterwards, also after a
  crash or a restart, but never over something the person chose since.
- **Private things stay private.** No logging of keys, names or paths. `signifer report` is made to be posted in public.

## Where things are

| Place | What it does |
|---|---|
| `signifer/model.py` | The data, and the checks on everything that comes in |
| `signifer/bus.py` | The contract between window and service. Its first comment describes every field. Update it with any change |
| `signifer/service/` | The background service. `controller.py` joins the parts; `fake.py` has the simulated hardware |
| `signifer/ui/` | The window, one file for each page. It only shows what the service reports and sends choices |
| `signifer/update.py` | The only part that uses the internet. It runs by itself, because installing an update restarts the service |
| `signifer/cli.py` | The `signifer` command. It must not load GTK, so it has its own copy of a few words; a test compares them |
| `packaging/` | Installer, packages, root helpers, TuneD profiles and the Quick Settings extension |

A new setting usually touches the model, the contract, the controller, one page, `docs/guide.md` and the tests. Check
whether the command and scenes need it too.

## Check your work

```sh
/usr/bin/python3 -m unittest                      # everything, about 3 minutes
/usr/bin/python3 -m unittest tests.test_cooling   # one file
```

Use `/usr/bin/python3`. Another Python on the path often lacks the GTK bindings. The window tests need
`gtk4-broadwayd` and `dbus-daemon`, the update tests need `ssh-keygen`, `openssl` and `git`, and both skip without them, so read the last line: only a plain `OK` counts.

- Write a test for what a person can see, and make sure it fails without your change.
- Support the oldest versions in the README: Python 3.13, GTK 4.18, libadwaita 1.7.
- Window text follows the [GNOME guidelines](https://developer.gnome.org/hig/guidelines/writing-style.html): plain words,
  Header Capitalization for titles, and no period after a single sentence.
- For a change to the window, look at it at 360 pixels wide, with large text, and in dark style.
- Say what you did not check. "Tested only with simulated hardware" is a useful sentence.
