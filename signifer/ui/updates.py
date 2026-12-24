"""New versions: the Updates dialog, and what Home says about them."""
import re
import sys
import time

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from .. import __version__, update
from .pages import Page, group, match_rows, setup_row

UPDATER = [sys.executable, "-m", "signifer.update"]
PRIVACY = ("Checking asks GitHub which versions there are. GitHub sees your IP address, but nothing about you or "
           "your laptop is sent. An update is installed only if it is signed by Signifer’s maker. The text about what changed is not signed.")

REOPENS = "Updating. Keep this window open, and Signifer reopens by itself"

MOST_TEXT, LONGEST_RUN = 10_000, 40  # characters; laying out more, or one long word, freezes the window


def plain(notes: str) -> str:
    """Release notes come from the internet, so they are only ever shown as text. This leaves out the Markdown signs."""
    text = "".join(c for c in notes if c == "\n" or c.isprintable())
    text = re.sub(r"\[([^\[\]\n]*)\]\([^()\n]*\)", r"\1", text)
    text = re.sub(r"^#+ +", "", text, flags=re.MULTILINE)
    text = re.sub(r"^( *)[-*] +", r"\1• ", text, flags=re.MULTILINE)
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"\*\*|`", "", text).strip())
    return re.sub(rf"\S{{{LONGEST_RUN}}}(?=\S)", "\\g<0>\u200b", text)  # a place to break the line


def news(releases: list[dict]) -> list[tuple[str, str]]:
    """Versions and what changed in them, up to MOST_TEXT in all."""
    found, room = [], MOST_TEXT
    for release in releases:
        text = plain(release["notes"]) or "No description"
        if len(text) > room:
            return [*found, (release["version"], text[:room] + "…\n\nThe rest is on GitHub")]
        found.append((release["version"], text))
        room -= len(text)
    return found


class Updates:
    """What is known about new versions. Only start() connects to the internet, in a process of its own."""

    def __init__(self, reopen):
        self._reopen = reopen  # called after an update that the user started
        self.busy, self.problem = None, None  # busy is the command that is running
        self.listeners = []
        self.look()

    def look(self):
        """At files only."""
        refusal = update.refusal()
        self.installed, self.outdated = update.installed(), update.outdated()
        self.releases = [] if refusal else update.known()
        self.offer = update.offered(self.releases)
        self.daily, self.unattended = update.checks_daily(), update.state_file("install").exists()
        self.ask = not (self.daily or update.state_file("asked").exists() or refusal)
        try:
            self.checked = update.state_file("found.json").stat().st_mtime
        except OSError:
            self.checked = None
        for listener in list(self.listeners):
            listener()

    def start(self, *command: str):
        self._run(command[0], [*UPDATER, *command])

    def set_daily(self, on: bool, then=lambda: None):
        problem = None if on else self._save("install", False) or self._save("asked", True)
        self._run("timer", ["systemctl", "--user", "enable" if on else "disable", "--now", update.TIMER], then)
        self.problem = self.problem or problem

    def answer(self, yes: bool):
        """To the question on Home."""
        if yes:
            self.set_daily(True, then=lambda: self.start("check"))
        else:
            self.problem = self._save("asked", True)
            self.look()

    def set_unattended(self, on: bool):
        self.problem = self._save("install", on)
        self.look()

    def _save(self, name, on) -> str | None:
        flag = update.state_file(name)
        try:
            if on:
                flag.parent.mkdir(exist_ok=True)
                flag.touch()
            else:
                flag.unlink(missing_ok=True)
        except OSError as error:
            what = "Install Automatically could not be changed" if name == "install" else "Your answer could not be saved"
            return f"{what}: {error.strerror}"

    def _run(self, name, command, then=lambda: None):
        if self.busy:
            self.look()  # puts back the switch that was just changed
            return

        def done(process, result):
            error = process.communicate_finish(result)[2].get_data().decode(errors="replace")
            self.busy = None
            if not process.get_successful():
                self.problem = (error.strip().splitlines() or ["The updater stopped"])[-1]
            self.look()
            if process.get_successful():
                (self._reopen if name == "install" else then)()
        self.busy, self.problem = name, None
        try:
            Gio.Subprocess.new(command, Gio.SubprocessFlags.STDERR_PIPE).communicate_async(None, None, done)
        except GLib.Error as error:
            self.busy, self.problem = None, error.message
        self.look()


class UpdateCard(Adw.PreferencesGroup):
    """Hidden unless there is something to do."""

    def __init__(self, window):
        super().__init__()
        self._window, self._updates, self._setup = window, window.updates, {}
        updates = self._updates
        self._failed, _ = self._row("dialog-warning-symbolic", ("Updates", window.show_updates))
        self._ask, self._turn_on = self._row(
            "software-update-available-symbolic", ("Turn On", lambda: updates.answer(True)))
        self._ask.set_title("Check for updates once a day?")
        self._ask.set_subtitle("GitHub sees your IP address, but nothing about you is sent")
        self._no = Gtk.Button(icon_name="window-close-symbolic", tooltip_text="No Thanks", valign=Gtk.Align.CENTER,
                              css_classes=["flat"])
        self._no.update_property([Gtk.AccessibleProperty.LABEL], ["No Thanks"])
        self._no.connect("clicked", lambda _: updates.answer(False))
        self._ask.add_suffix(self._no)
        self._new, self._install = self._row(
            "software-update-available-symbolic", ("Update", lambda: updates.start("install", updates.offer)))
        self._new.connect("activated", lambda _: window.show_updates())
        self._install.add_css_class("suggested-action")
        self._restart, _ = self._row("view-refresh-symbolic", ("Restart", window.restart))
        self._restart.set_subtitle("This window still runs the version from before")
        self._updates.listeners.append(self._show)
        self._show()

    def _row(self, icon, *buttons):
        row = Adw.ActionRow(use_markup=False)
        row.add_prefix(Gtk.Image(icon_name=icon, css_classes=["accent"]))
        made = [Gtk.Button(label=label, valign=Gtk.Align.CENTER) for label, _ in buttons]
        for button, (_, act) in zip(made, buttons):
            button.connect("clicked", lambda _, act=act: act())
            row.add_suffix(button)
        self.add(row)
        return row, *made

    def _show(self):
        updates, problem = self._updates, self._updates.problem or ""
        if problem and problem != self._failed.get_title():
            self._window.say(problem)
        self._failed.set_title(problem)
        self._failed.set_visible(bool(problem))
        self._new.set_visible(bool(updates.releases))
        if updates.releases:
            self._new.set_title(f"Signifer {updates.offer or updates.releases[0]['version']} is available")
        about = REOPENS if updates.busy == "install" else "Press to see what’s new"
        if about == REOPENS != self._new.get_subtitle():
            self._window.say(REOPENS)
        self._new.set_subtitle(about)
        # Not a second button, which would not fit a narrow window. And not when the second press of a double click lands on it.
        self._new.set_activatable(about != REOPENS)
        self._install.set_visible(bool(updates.offer))
        self._ask.set_visible(updates.ask and not updates.releases)
        for button in (self._install, self._turn_on, self._no):
            button.set_sensitive(not updates.busy)
        self._restart.set_visible(updates.installed != __version__)
        self._restart.set_title(f"Signifer {updates.installed} is installed")
        match_rows(self._setup, updates.outdated, self._add_setup, self.remove)
        self.set_visible(bool(problem or updates.releases or updates.outdated or self._ask.get_visible() or self._restart.get_visible()))

    def _add_setup(self, item):
        name, command = item
        row = setup_row(self._window, command, f"{name} is out of date. To update it, run this in a terminal")
        self.add(row)
        return row


class UpdateDialog(Adw.Dialog):
    def __init__(self, window):
        super().__init__(title="Updates", content_width=520, content_height=640)
        self._updates, self._showing, self._notes = window.updates, False, {}
        updates, refusal = self._updates, update.refusal()

        self._message = Adw.Banner(use_markup=False)
        self._status = Adw.ActionRow(use_markup=False)
        self._spinner = Adw.Spinner()
        self._status.add_suffix(self._spinner)
        self._install = Adw.ButtonRow()
        self._install.connect("activated", lambda _: updates.start("install", updates.offer))
        self._restart = Adw.ButtonRow(title="Restart Signifer")
        self._restart.connect("activated", lambda _: window.restart())
        for button in (self._install, self._restart):
            button.add_css_class("suggested-action")
        self._check = Adw.ButtonRow(title="Check for Updates")
        self._check.connect("activated", lambda _: updates.start("check"))
        self._news = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)

        self._daily = Adw.SwitchRow(title="Check Automatically", subtitle="Once a day")
        self._daily.connect("notify::active", self._chosen, updates.set_daily)
        self._unattended = Adw.SwitchRow(title="Install Automatically", subtitle="Without asking. This restarts the background service")
        self._unattended.connect("notify::active", self._chosen, updates.set_unattended)
        automatic = group(self._daily, self._unattended, title="Automatic Updates", description=PRIVACY)

        self._refusal = refusal
        for part in (self._check, automatic):
            part.set_visible(not refusal)
        view = Adw.ToolbarView(content=Page(
            group(self._status, self._install, self._restart, self._check), self._news, automatic))
        view.add_top_bar(Adw.HeaderBar())
        view.add_top_bar(self._message)
        self.set_child(view)
        updates.listeners.append(self._show)
        self.connect("closed", lambda _: updates.listeners.remove(self._show))
        updates.look()

    def _chosen(self, row, _, send):
        if not self._showing:
            GLib.idle_add(send, row.get_active())  # a redraw now would count as another choice

    def _show(self):
        updates, newer = self._updates, self._updates.installed != __version__
        self._showing = True
        self._message.set_title(updates.problem or "")
        self._message.set_revealed(bool(updates.problem))
        self._status.set_title(f"Signifer {updates.installed}" + (" is installed" if newer else ""))
        self._status.set_subtitle(self._explain(newer))
        self._spinner.set_visible(updates.busy in ("check", "install"))
        self._install.set_title(f"Update to {updates.offer}")
        self._install.set_visible(bool(updates.offer) and not self._refusal)
        self._restart.set_visible(newer)
        if updates.busy != "timer":  # until systemctl is done, the switch shows what was chosen
            self._daily.set_active(updates.daily)
        self._unattended.set_active(updates.daily and updates.unattended)
        for part in (self._install, self._restart, self._check, self._daily, self._unattended):
            part.set_sensitive(not updates.busy)
        self._unattended.set_sensitive(updates.daily and not updates.busy)
        notes = news(updates.releases)
        match_rows(self._notes, notes, self._add_notes, self._news.remove)
        self._news.set_visible(bool(notes))
        self._showing = False

    def _explain(self, newer):
        updates = self._updates
        if updates.busy == "check":
            return "Asking GitHub for new versions"
        if updates.busy == "install":
            return REOPENS
        if self._refusal:
            return self._refusal
        if updates.releases and not updates.offer:
            return f"{updates.releases[0]['version']} has no signed download yet, so Signifer cannot check who made it. Try again later"
        if newer:
            return "Restart Signifer to use it"
        if not updates.checked:
            return "Not checked for updates yet"
        when = time.strftime("%-d %b, %H:%M", time.localtime(updates.checked))
        return f"Checked {when}" if updates.releases else f"The newest version. Checked {when}"

    def _add_notes(self, release):
        version, text = release
        label = Gtk.Label(label=text, xalign=0, wrap=True,
                          wrap_mode=Pango.WrapMode.WORD_CHAR, margin_top=12, margin_bottom=12, margin_start=12,
                          margin_end=12)
        part = group(Adw.PreferencesRow(child=label, activatable=False, focusable=False), title=f"New in {version}")
        self._news.append(part)
        return part
