"""The window: keeps its pages in step with the service, and sends the user's choices."""
from gi.repository import Adw, Gio, GLib, Gtk

from .. import __version__
from ..bus import APP_ID, Client
from ..report import report
from .advanced import AdvancedDialog
from .animations import AnimationDialog
from .automation import AutomationPage
from .home import HomePage
from .keyboard import KeyboardPage
from .pages import BatteryPage, PerformancePage, TwoColumnPage
from .play import GAMES
from .updates import UpdateDialog, Updates

REFRESH_SECONDS = 2
HISTORY_SECONDS = 60
LOOK_SECONDS = 60
SETTLE_MS = 250
SHORTCUTS_DIALOG = hasattr(Adw, "ShortcutsDialog")  # new in libadwaita 1.8
WEBSITE = "https://github.com/spicyneutrino/signifer"
PAGES = "home", "keyboard", "battery", "performance", "automation"  # in the order of Ctrl+1 to Ctrl+5

CSS = """
.tile { padding: 6px; border-radius: 12px; font-weight: normal; }
.tile image { color: white; background: rgba(0, 0, 0, 0.5); border-radius: 99px; padding: 4px; }
.tile:checked { background: alpha(@accent_bg_color, 0.15); box-shadow: inset 0 0 0 2px @accent_color; }
/* Room for five page names at 360 px. */
viewswitcherbar viewswitcher.narrow { margin-left: -12px; margin-right: -12px; border-spacing: 0; }
viewswitcherbar viewswitcher button.toggle > stack > box.narrow { font-size: 0.68rem; }
viewswitcherbar viewswitcher button.toggle > stack > box.narrow > label { padding-left: 0; padding-right: 0; }
.tile + .edit { margin: 10px; min-width: 28px; min-height: 28px; padding: 0; }
/* Adwaita's 55% has too little contrast for small text in the light style. High contrast has its own value. */
window.normal-contrast { --dim-opacity: 70%; }
.scene, .reading { padding: 12px 10px; }
.scene.current { box-shadow: inset 0 0 0 2px @accent_color; }
"""


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Gtk.Application):
        super().__init__(application=app, title="Signifer", default_width=900, default_height=760,
                         width_request=360, height_request=300)
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            self.get_display(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        style = Adw.StyleManager.get_default()
        self._style_signal = style.connect("notify::high-contrast", self._contrast_changed)
        self._contrast_changed(style)
        for name, act in (("close-top", self._close_top), ("quit", self._quit), ("page", self._go_to_page), ("play", self._play),
                          ("shortcuts", self._show_shortcuts), ("updates", self.show_updates), ("about", self._show_about)):
            action = Gio.SimpleAction.new(name, GLib.VariantType("s") if name in ("page", "play") else None)
            action.connect("activate", act)
            self.add_action(action)

        self.state: dict | None = None
        self._updating = False  # widgets are being set from state, so their signals are not user choices
        self._generation = 0  # counts user choices; an answer to an older question is stale
        self._balancing = 0  # the same for the color matching
        self._settling = 0  # timer id while a lighting choice waits to be sent
        self._sending = 0  # choices the service has not finished; until then it still reports the old values
        self._fetching = self._fetch_again = False
        self._timer = 0
        self._history_timer = 0
        self.updates = Updates(self._updated)
        self._looked = GLib.get_monotonic_time()

        self._pages = {
            "home": (HomePage(self), "Home", "user-home-symbolic"),
            "keyboard": (KeyboardPage(self), "Keyboard", "input-keyboard-symbolic"),
            "battery": (BatteryPage(self), "Battery", "battery-symbolic"),
            "performance": (PerformancePage(self), "Power", "power-profile-performance-symbolic"),
            "automation": (AutomationPage(self), "Scenes", "media-playlist-repeat-symbolic"),
        }
        # With pages of one size, a new value on a hidden page would draw the window again.
        self.views = Adw.ViewStack(hhomogeneous=False, vhomogeneous=False)
        for name, (page, title, icon) in self._pages.items():
            self.views.add_titled_with_icon(page, name, title, icon)
        self.views.connect("notify::visible-child", lambda *_: self._follow_history())

        self._banner = Adw.Banner()
        self._banner.connect("button-clicked", lambda _: self._send(
            self._client.set_lighting, self.state["lighting"]))
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self._banner)
        content.append(self.views)
        self._stack = Gtk.Stack()
        self._stack.add_named(Adw.Spinner(), "loading")
        self._stack.add_named(Adw.StatusPage(
            icon_name="network-offline-symbolic", title="Background Service Not Running",
            description="Signifer can’t reach the service that talks to your laptop. "
                        "This page goes away by itself when the service is back."), "offline")
        self._stack.add_named(content, "ready")
        self._toasts = Adw.ToastOverlay(child=self._stack)

        self._header = Adw.HeaderBar()
        games = Gio.Menu()
        for name, dialog in GAMES.items():
            games.append(dialog.TITLE, f"win.play::{name}")
        menu = Gio.Menu()
        menu.append_submenu("_Play", games)
        if SHORTCUTS_DIALOG:
            menu.append("_Keyboard Shortcuts", "win.shortcuts")
        menu.append("_Updates", "win.updates")
        menu.append("_About Signifer", "win.about")
        self._header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", tooltip_text="Main Menu", primary=True,
                                             menu_model=menu))
        self._switcher = Adw.ViewSwitcher(stack=self.views, policy=Adw.ViewSwitcherPolicy.WIDE)
        self._switcher_bar = Adw.ViewSwitcherBar(stack=self.views)
        toolbar = Adw.ToolbarView(content=self._toasts)
        toolbar.add_top_bar(self._header)
        toolbar.add_bottom_bar(self._switcher_bar)
        self.set_content(toolbar)

        self._narrow = False
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 840sp"))
        breakpoint.connect("apply", lambda *_: self._place_switcher(narrow=True))
        breakpoint.connect("unapply", lambda *_: self._place_switcher(narrow=False))
        self.add_breakpoint(breakpoint)
        self._show("loading")

        self._client = Client(self._changed)
        self.connect("map", self._visibility_changed)
        self.connect("unmap", self._visibility_changed)
        self.connect("notify::suspended", self._visibility_changed)
        self.connect("close-request", self._closing)
        self.connect("notify::focus-widget", self._focus_changed)
        self.connect("notify::visible-dialog", self._dialog_changed)

    def _dialog_changed(self, *_):
        """Keys pressed in a dialog do not reach the shortcuts of the app."""
        dialog = self.get_visible_dialog()
        if dialog and not hasattr(dialog, "closes"):
            dialog.closes = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.CAPTURE)  # before a game
            for keys, action in ("<Control>w", "win.close-top"), ("<Control>q", "win.quit"):
                dialog.closes.add_shortcut(Gtk.Shortcut.new(
                    Gtk.ShortcutTrigger.parse_string(keys), Gtk.NamedAction.new(action)))
            dialog.add_controller(dialog.closes)

    def _focus_changed(self, *_):
        """A control that is turned off loses the focus. A dialog needs it somewhere, or Escape does not close it."""
        def move():
            if self.get_visible_dialog() and not self.get_focus():
                self.get_visible_dialog().grab_focus()
        if not self.get_focus():
            GLib.idle_add(move)

    def say(self, text: str):
        """For screen readers, which do not notice toasts, banners and changed labels."""
        self.announce(text, Gtk.AccessibleAnnouncementPriority.MEDIUM)

    def _contrast_changed(self, style, *_):
        (self.remove_css_class if style.get_high_contrast() else self.add_css_class)("normal-contrast")

    def _close_top(self, *_):
        (self.get_visible_dialog() or self).close()

    def _quit(self, *_):
        """From a dialog."""
        self.close()  # closes only the dialog
        if not self.get_visible_dialog():  # it can ask about unsaved changes
            self.close()

    def _go_to_page(self, _, name):
        if not self.get_visible_dialog() and self._stack.get_visible_child_name() == "ready":
            self.views.set_visible_child_name(name.get_string())

    def _play(self, _, name):
        if not self.get_visible_dialog() and self._stack.get_visible_child_name() == "ready":
            GAMES[name.get_string()](self).present(self)

    def _show_shortcuts(self, *_):
        if not SHORTCUTS_DIALOG or self.get_visible_dialog():
            return
        dialog = Adw.ShortcutsDialog()
        for title, items in (("Pages", [(page[1], f"<Control>{n}") for n, page in enumerate(self._pages.values(), 1)]),
                             ("General", [("Main Menu", "F10"), ("Keyboard Shortcuts", "<Control>question"),
                                          ("Close Dialog or Window", "<Control>w"), ("Quit", "<Control>q")])):
            section = Adw.ShortcutsSection.new(title)
            for name, keys in items:
                section.add(Adw.ShortcutsItem.new(name, keys))
            dialog.add(section)
        dialog.present(self)

    def show_updates(self, *_):
        if not self.get_visible_dialog():
            UpdateDialog(self).present(self)

    def _updated(self):
        if isinstance(self.get_visible_dialog(), UpdateDialog | None):  # another may hold unsaved work
            self.restart()

    def restart(self):
        self.get_application().restarting = True
        for dialog in self.get_dialogs():
            dialog.force_close()
        self.close()

    def _show_about(self, *_):
        if not self.get_visible_dialog():
            ready = self._stack.get_visible_child_name() == "ready"
            about = Adw.AboutDialog(
                application_name="Signifer", application_icon=APP_ID, developer_name="spicyneutrino", version=__version__,
                comments="Controls for Lenovo Legion laptops. Not made, supported or endorsed by Lenovo.",
                website=WEBSITE, issue_url=f"{WEBSITE}/issues/new?template=problem.yml",
                copyright="© 2026 spicyneutrino", license_type=Gtk.License.GPL_3_0_ONLY,
                debug_info=report(self.state if ready else None), debug_info_filename="signifer-report.txt")
            about.add_link("Tell Us How Your Laptop Works", f"{WEBSITE}/issues/new?template=laptop.yml")
            about.present(self)

    # Showing what the service reports

    def refresh(self) -> bool:
        if self._fetching:
            self._fetch_again = True
            return GLib.SOURCE_CONTINUE
        self._fetching = True
        generation = self._generation

        def done(state, error):
            self._fetching = False
            if self._fetch_again:
                self._fetch_again = False
                self.refresh()
            if generation != self._generation or self._settling or self._balancing or self._sending:
                return  # the user has chosen something since; that choice ends in its own refresh
            if error:
                self._show("offline")
                return
            self.state = state
            self._render()
            self._show("ready")
            if GLib.get_monotonic_time() - self._looked > LOOK_SECONDS * 1_000_000:
                self._looked = GLib.get_monotonic_time()
                self.updates.look()  # the timer may have found or installed a new version
        self._client.get_state(done)
        return GLib.SOURCE_CONTINUE

    def _render(self):
        self._updating = True
        try:
            for page, *_ in self._pages.values():
                page.update(self.state)
        finally:
            self._updating = False
        errors = self.state["errors"]
        if errors:
            title = "\n".join(errors.values())
            if title != self._banner.get_title() or not self._banner.get_revealed():
                self.say(title)
            self._banner.set_title(title)
            self._banner.set_button_label("Try Again" if "keyboard" in errors and self.state["lighting"] else None)
        self._banner.set_revealed(bool(errors))

    def _show(self, name):
        changed = name != self._stack.get_visible_child_name()
        self._stack.set_visible_child_name(name)
        self.lookup_action("play").set_enabled(name == "ready")
        if changed:
            self._follow_history()
        self._place_switcher(self._narrow)

    def _place_switcher(self, narrow):
        self._narrow = narrow
        ready = self._stack.get_visible_child_name() == "ready"
        self._header.set_title_widget(self._switcher if ready and not narrow else None)
        self._switcher_bar.set_reveal(ready and narrow)
        for page, *_ in self._pages.values():
            if isinstance(page, TwoColumnPage):
                page.set_narrow(narrow)

    def _changed(self):
        if self._timer:
            self.refresh()

    def _visibility_changed(self, *_):
        visible = self.get_mapped() and not self.is_suspended()
        if visible and not self._timer:
            self._timer = GLib.timeout_add_seconds(REFRESH_SECONDS, self.refresh)
            self.refresh()
            self._follow_history()
        elif not visible and self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
            self._follow_history()

    def _follow_history(self):
        """Fetch the history now and every minute, but only while a page that draws it is on screen."""
        if self._history_timer:
            GLib.source_remove(self._history_timer)
            self._history_timer = 0
        page = self.views.get_visible_child()
        if not self._timer or self._stack.get_visible_child_name() != "ready" or not hasattr(page, "show_history"):
            return

        def fetch():
            self._client.get_history(page.show_history)
            return GLib.SOURCE_CONTINUE
        self._history_timer = GLib.timeout_add_seconds(HISTORY_SECONDS, fetch)
        fetch()

    # Sending what the user chooses

    def set_profile(self, profile: str):
        self._send_value("profile", self._client.set_profile, profile)

    def set_charge_limit(self, enabled: bool):
        self._send_value("charge_limit", self._client.set_charge_limit, enabled)

    def get_colors(self, done):
        self._client.get_colors(done)

    def show_game(self, colors, done):
        self._client.show_game(colors, done)

    def set_pause_on_battery(self, enabled: bool):
        self._send(self._client.set_pause_on_battery, enabled)

    def set_plays_on_battery(self, enabled: bool):
        self._send(self._client.set_plays_on_battery, enabled)

    def set_dark_when_away(self, enabled: bool):
        self._send(self._client.set_dark_when_away, enabled)

    def set_balance(self, balance: dict):
        """Sent only when the user has settled on it, because a shaken slider would flash."""
        if self._updating:
            return
        self._generation += 1
        self.state = {**self.state, "balance": balance}
        if self._balancing:
            GLib.source_remove(self._balancing)
        self._balancing = GLib.timeout_add(SETTLE_MS, self._send_balance)

    def _send_balance(self):
        self._balancing = 0
        self._send(self._client.set_balance, self.state["balance"])
        return GLib.SOURCE_REMOVE

    def set_refresh(self, hz: int):
        self._send_value("refresh_hz", self._client.set_refresh, hz)

    def set_cooling(self, enabled: bool):
        self._send(self._client.set_cooling, enabled)

    def set_charge_full_once(self, enabled: bool):
        self._send(self._client.set_charge_full_once, enabled)

    def apply_scene(self, id: str):
        self._settle()  # an older lighting choice must not arrive after the scene's
        self._send(self._client.apply_scene, id, self._report)  # it can wait for a password

    def set_scenes(self, scenes: list[dict], finished=None):
        self._send_list("scenes", self._client.set_scenes, scenes, finished)

    def set_animations(self, own: list[dict], finished=None):
        self._settle()  # the service must not hear of a deleted animation in an older lighting choice
        old = {animation["id"] for animation in self.state["own_animations"]}
        self.state = {**self.state, "animations": [a for a in self.state["animations"] if a["id"] not in old] + [
            {"id": a["id"], "name": a["name"]} for a in own]}
        self._send_list("own_animations", self._client.set_animations, own, finished)

    def edit_animation(self, id: str | None = None):
        AnimationDialog(self, next((a for a in self.state["own_animations"] if a["id"] == id), None)).present(self)

    def show_advanced(self):
        AdvancedDialog(self).present(self)

    def get_advanced(self, done):
        self._client.get_advanced(done)

    def set_advanced(self, change: dict, finished):
        self._send(self._client.set_advanced, change, finished)

    def end_advanced_mode(self, finished):
        """Go back to the normal power mode, which needs no password."""
        self._send(self._client.set_profile, self.state["profile"] or "balanced", finished)

    def set_rules(self, rules: list[dict], finished=None):
        self._send_list("rules", self._client.set_rules, rules, finished)

    def set_alerts(self, alerts: list[str]):
        self._send_list("alerts", self._client.set_alerts, alerts)

    def copy(self, text: str):
        self.get_clipboard().set(text)
        self._toasts.add_toast(Adw.Toast(title="Copied"))
        self.say("Copied")

    def set_lighting(self, lighting: dict):
        """Show the choice at once, but send it only when the user has settled on it."""
        if self._updating:
            return
        self._generation += 1
        self._choose("lighting", lighting)
        self.state["paused"] = []
        if lighting["kind"] != "off":
            self.state["last_lit"] = lighting
        self._render()
        if self._settling:
            GLib.source_remove(self._settling)
        self._settling = GLib.timeout_add(SETTLE_MS, self._send_lighting)

    def _send_lighting(self):
        self._settling = 0
        self._send(self._client.set_lighting, self.state["lighting"])
        return GLib.SOURCE_REMOVE

    def _settle(self):
        """Send a waiting lighting choice now."""
        if self._settling:
            GLib.source_remove(self._settling)
            self._send_lighting()

    def _choose(self, name, value):
        """The user's own choice, so a rule no longer holds it."""
        self.state = {**self.state, name: value, "held": [other for other in self.state["held"] if other != name]}

    def _send_value(self, name, method, value):
        """Remember the choice, because another one can draw the window again before the service has finished."""
        if not self._updating:
            self._choose(name, value)
            self._send(method, value)

    def _send_list(self, name, method, value, finished=None):
        """Show the new list at once, because the next choice is made from it."""
        if self._updating:
            return
        self.state = {**self.state, name: value}
        self._send(method, value, finished)
        self._render()

    def _send(self, method, value, finished=None):
        """finished receives the error, if any. Without it, the error is shown here."""
        if self._updating:
            return
        self._generation += 1
        waits = not finished  # a dialog can wait minutes for a password, and shows its own progress
        self._sending += waits

        def done(_result, error):
            self._sending -= waits
            self._generation += waits
            (finished or self._report)(error)
            self.refresh()  # also puts the control back if the command failed
        method(value, done)

    def _report(self, error):
        if error:
            self._toasts.add_toast(Adw.Toast(title=error, use_markup=False))
            self.say(error)

    def _closing(self, *_):
        if self._balancing or self._settling:
            if self._balancing:
                GLib.source_remove(self._balancing)
                self._send_balance()
            self._settle()
            Gio.bus_get_sync(Gio.BusType.SESSION).flush_sync()
        if self._style_signal:
            Adw.StyleManager.get_default().disconnect(self._style_signal)
            self._style_signal = 0
        return False
