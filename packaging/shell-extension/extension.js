// Installs with Signifer. Do not upload it to extensions.gnome.org, which does not accept AI-written extensions.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Shell from 'gi://Shell';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {QuickMenuToggle, SystemIndicator} from 'resource:///org/gnome/shell/ui/quickSettings.js';

const APP = 'io.github.spicyneutrino.Signifer.desktop';
const NAME = 'io.github.spicyneutrino.Signifer.Service';
const PATH = '/io/github/spicyneutrino/Signifer/Service';
const ICON = 'media-playlist-repeat-symbolic';  // the window's icon for scenes
const TIMEOUT_MS = 35_000;  // both as in signifer/bus.py
const PASSWORD_MS = 600_000;  // a scene with limits asks for one

const ScenesToggle = GObject.registerClass(
class SigniferScenesToggle extends QuickMenuToggle {
    _init() {
        super._init({title: 'Scenes', iconName: ICON, menuButtonAccessibleName: 'Open scenes menu'});
        this._cancellable = new Gio.Cancellable();
        this.menu.setHeader(ICON, 'Scenes');
        this._section = new PopupMenu.PopupMenuSection();
        this.menu.addMenuItem(this._section);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this.menu.addAction('Open Signifer', () => {
            Main.overview.hide();
            Main.panel.closeQuickSettings();
            Shell.AppSystem.get_default().lookup_app(APP)?.activate();
        });
        this.connect('clicked', () => this.menu.open());
        this.menu.connect('open-state-changed', (_menu, isOpen) => {
            if (isOpen)
                this._refresh();
        });
        this._refresh();
    }

    destroy() {
        this._cancellable.cancel();
        this.menu.destroy();
        super.destroy();
    }

    _refresh() {
        this._call('GetState', null, TIMEOUT_MS, (reply, error) => {
            const scenes = error ? null : JSON.parse(reply[0]).scenes;
            const shown = JSON.stringify(scenes);
            if (shown === this._shown)
                return;  // rebuilding an open menu would lose the keyboard focus
            this._shown = shown;
            this._section.removeAll();
            for (const {id, name} of scenes ?? [])
                this._section.addAction(name, () => this._apply(id, name));
            if (!scenes?.length) {
                this._section.addAction(scenes ? 'No Scenes' : 'Background Service Not Running', () => {})
                    .setSensitive(false);
            }
        });
    }

    _apply(id, name) {
        this._call('ApplyScene', new GLib.Variant('(s)', [id]), PASSWORD_MS, (_reply, error) => {
            if (error) {
                const ours = Gio.DBusError.get_remote_error(error) === `${NAME}.Error`;
                Gio.DBusError.strip_remote_error(error);
                Main.notifyError(`Could not apply “${name}”`,
                    ours ? error.message : 'The background service is not answering');
            }
        });
    }

    _call(method, args, timeout, done) {
        // Opening the menu must not start a service the user stopped.
        Gio.DBus.session.call(NAME, PATH, NAME, method, args, null, Gio.DBusCallFlags.NO_AUTO_START,
            timeout, this._cancellable, (bus, result) => {
                let reply, error;
                try {
                    reply = bus.call_finish(result).deepUnpack();
                } catch (e) {
                    if (e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                        return;
                    error = e;
                }
                done(reply, error);
            });
    }
});

export default class SigniferExtension extends Extension {
    enable() {
        this._indicator = new SystemIndicator();
        this._indicator.quickSettingsItems.push(new ScenesToggle());
        Main.panel.statusArea.quickSettings.addExternalIndicator(this._indicator);
    }

    disable() {
        this._indicator.quickSettingsItems.forEach(item => item.destroy());
        this._indicator.destroy();
        this._indicator = null;
    }
}
