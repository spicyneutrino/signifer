import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from gi.repository import GLib

from signifer import __version__
from signifer.model import Scene
from signifer.service.config import Settings, dump

REPO = Path(__file__).resolve().parent.parent
SETTINGS = ".config/signifer/config.json"
COMMAND = ".local/bin/signifer"
METAINFO = "io.github.spicyneutrino.Signifer.metainfo.xml"
EXTENSION = ".local/share/gnome-shell/extensions/signifer@spicyneutrino.github.io"


class PackagingTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.home = root / 'home with space, 100% "$HOME" `id` \\ & more'
        self.app = self.home / ".local/share/signifer"
        self.home.mkdir()

        self.source = root / "source"
        ignore = shutil.ignore_patterns("__pycache__")
        for folder in ("assets", "packaging", "signifer"):
            shutil.copytree(REPO / folder, self.source / folder, ignore=ignore)

        # Stands in for the real systemctl, which these tests must never reach.
        self.systemctl_log = root / "systemctl.log"
        fake = root / "bin/systemctl"
        fake.parent.mkdir()
        fake.write_text(f'#!/bin/sh\necho "$@" >> {shlex.quote(str(self.systemctl_log))}\n')
        fake.with_name("gdbus").write_text("#!/bin/sh\necho \"('{}',)\"\n")
        for tool in (fake, fake.with_name("gdbus")):
            tool.chmod(0o755)
        self.env = {"HOME": str(self.home), "PATH": f"{fake.parent}:/usr/bin"}

    def test_app_and_packages_have_the_same_version(self):
        self.assertIn(f"\nVersion:        {__version__}\n", (REPO / "packaging/signifer.spec").read_text())
        self.assertIn(f"\npkgver={__version__}\n", (REPO / "packaging/PKGBUILD").read_text())
        self.assertIn(f"\nVersion: {__version__}\n", (REPO / "packaging/debian/signifer.dsc").read_text())
        self.assertIn(f"signifer ({__version__}-1) ", (REPO / "packaging/debian/debian.changelog").read_text())
        newest = ET.parse(REPO / "packaging" / METAINFO).find("releases/release")
        self.assertEqual(newest.get("version"), __version__)

    def test_store_page_is_installed_with_the_app(self):
        self.run_script("install.sh", "--no-start")
        page = ET.parse(self.home / ".local/share/metainfo" / METAINFO)
        entry = self.home / ".local/share/applications" / page.findtext("launchable")
        self.assertTrue(entry.exists())
        self.run_script("uninstall.sh", "--no-start")
        self.assertEqual(self.files(), set())

    def test_system_package_does_not_point_to_the_build_folder(self):
        root = self.home / "root"
        temporary = self.home.parent / "with space"
        temporary.mkdir()
        subprocess.run([self.source / "packaging/stage.sh", root], env=self.env | {"TMPDIR": str(temporary)},
                       check=True, capture_output=True)
        files = [path for path in root.rglob("*") if path.is_file()]
        for path in files:
            self.assertNotIn(str(self.home.parent).encode(), path.read_bytes(), path)
        names = {str(path.relative_to(root)) for path in files}
        self.assertLessEqual({"usr/bin/signifer", "usr/lib/systemd/user/signifer.service",
                              "usr/lib/udev/rules.d/70-signifer.rules", "usr/lib/tuned/profiles/signifer-hot/tuned.conf",
                              "usr/share/signifer/setup-advanced.sh", f"usr/share/metainfo/{METAINFO}"}, names)
        self.assertEqual([name for name in names if "signifer-update" in name], [])  # packages never update themselves
        for file, text in (("lib/systemd/user/signifer.service", '"PYTHONPATH=/usr/share/signifer" '),
                           ("bin/signifer", "\nPYTHONPATH=/usr/share/signifer PYTHONSAFEPATH=1 exec "),
                           (f"share/applications/{METAINFO.removesuffix('.metainfo.xml')}.desktop",
                            '"PYTHONPATH=/usr/share/signifer" ')):
            self.assertIn(text, (root / "usr" / file).read_text())

    def run_script(self, name, *options, check=True):
        return subprocess.run([self.source / "packaging" / name, *options], env=self.env,
                              check=check, capture_output=True, text=True)

    def files(self):
        return {str(p.relative_to(self.home)) for p in self.home.rglob("*") if not p.is_dir()}

    def write(self, relative):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("mine")

    def test_installed_launcher_finds_the_installed_package(self):
        self.run_script("install.sh", "--no-start")
        entry = GLib.KeyFile()
        entry.load_from_file(
            str(self.home / ".local/share/applications/io.github.spicyneutrino.Signifer.desktop"), 0)
        command = entry.get_string("Desktop Entry", "Exec").replace("%%", "%")
        _, arguments = GLib.shell_parse_argv(command)
        self.assertEqual(arguments[-2:], ["-m", "signifer.ui"])
        found = subprocess.run(
            [*arguments[:-2], "-c", "import signifer; print(signifer.__file__)"],
            env=self.env, cwd=self.home, check=True, capture_output=True, text=True).stdout
        self.assertEqual(found.strip(), str(self.app / "signifer/__init__.py"))

    def test_command_runs_the_installed_package(self):
        self.run_script("install.sh", "--no-start")
        self.run_script("install.sh", "--no-start")  # an upgrade replaces its own command
        command = self.home / COMMAND
        nowhere = self.env | {"DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.home.parent}/no-bus"}
        self.assertIn("status", subprocess.run([command, "--help"], env=nowhere, cwd=self.home, check=True,
                                               capture_output=True, text=True).stdout)
        traced = subprocess.run([command, "scene", "a  b"], cwd=self.home, capture_output=True, text=True,
                                env=nowhere | {"PYTHONVERBOSE": "1"})
        self.assertIn(str(self.app / "signifer"), traced.stderr.replace("\\\\", "\\"))
        self.assertEqual(traced.returncode, 1)
        self.run_script("uninstall.sh", "--no-start")
        self.assertFalse(command.exists())

    def test_command_of_another_program_is_left_alone(self):
        self.write(COMMAND)
        command = self.home / COMMAND
        result = self.run_script("install.sh", "--no-start")
        self.assertIn("command was not installed", result.stderr)
        self.run_script("uninstall.sh", "--no-start")
        self.assertEqual(command.read_text(), "mine")
        for target in ("missing", "copy"):
            (self.home / "copy").write_text("# Made by the Signifer installer.\n")
            command.unlink()
            command.symlink_to(self.home / target)
            self.run_script("install.sh", "--no-start")
            self.run_script("uninstall.sh", "--no-start")
            self.assertEqual(command.readlink(), self.home / target)

    def test_unit_is_valid(self):
        self.run_script("install.sh", "--no-start")
        units = self.home / ".local/share/systemd/user"
        result = subprocess.run(["systemd-analyze", "--user", "verify", *units.iterdir()],
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    @unittest.skipUnless(Path("/run/systemd").is_dir(), "systemd-analyze needs /run/systemd, which build systems lack")
    def test_typing_reader_units_are_valid(self):
        folder = self.home / "units"
        shutil.copytree(self.source / "packaging/typing", folder)
        socket = folder / "signifer-typing.socket"
        socket.write_text(socket.read_text().replace("@USER@", "1000"))
        unit = folder / "signifer-typing.service"
        unit.write_text(unit.read_text().replace("/usr/local/libexec/signifer-typing", "/usr/bin/true"))
        result = subprocess.run(["systemd-analyze", "verify", socket, unit], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("signifer", result.stderr)  # it also reports other units on this system

    def test_upgrade_removes_deleted_modules(self):
        extra = self.source / "signifer/old_module.py"
        extra.write_text("")
        self.run_script("install.sh", "--no-start")
        self.assertTrue((self.app / "signifer/old_module.py").exists())
        extra.unlink()
        self.run_script("install.sh", "--no-start")
        self.assertFalse([name for name in self.files() if "old_module" in name])

    def test_extension_is_installed_upgraded_and_removed(self):
        self.write(".local/share/gnome-shell/extensions/other@example.org/extension.js")
        before = self.files()
        extra = self.source / "packaging/shell-extension/old.js"
        extra.write_text("")
        folder = self.home / EXTENSION
        self.assertIn(f"gnome-extensions enable {folder.name}", self.run_script("install.sh", "--no-start").stdout)
        self.assertTrue((folder / "old.js").exists())
        extra.unlink()
        self.run_script("install.sh", "--no-start")
        self.assertEqual({p.name for p in folder.iterdir()}, {"extension.js", "metadata.json"})
        self.assertEqual(json.loads((folder / "metadata.json").read_text())["uuid"], folder.name)
        self.run_script("uninstall.sh", "--no-start")
        self.assertEqual(self.files(), before)
        self.assertFalse(folder.exists())

    def test_failed_upgrade_keeps_the_installed_version(self):
        self.run_script("install.sh", "--no-start")
        before = self.files()
        (self.source / "signifer/model.py").write_text("def broken(")
        (self.source / "signifer/new_module.py").write_text("")
        self.assertNotEqual(self.run_script("install.sh", check=False).returncode, 0)
        self.assertEqual(self.files(), before)
        self.assertNotIn("def broken(", (self.app / "signifer/model.py").read_text())
        self.assertFalse(self.systemctl_log.exists())

    def test_uninstall_keeps_settings_and_unrelated_files(self):
        self.write(SETTINGS)
        (self.home / SETTINGS).write_text("{}")
        self.write(".config/other/config.json")
        self.write(".local/share/applications/other.desktop")
        self.write(".local/share/signifer/notes.txt")
        before = self.files()
        self.run_script("install.sh", "--no-start")
        self.run_script("uninstall.sh", "--no-start")
        self.assertEqual(self.files(), before)
        self.run_script("uninstall.sh", "--no-start", "--purge")
        self.assertEqual(self.files(), before - {SETTINGS})
        self.assertFalse(self.systemctl_log.exists())

    def test_service_is_restarted_on_install_and_stopped_on_uninstall(self):
        self.run_script("install.sh")
        self.assertIn("--user restart signifer.service", self.systemctl_log.read_text())
        gdbus = self.systemctl_log.with_name("bin") / "gdbus"
        gdbus.write_text((gdbus.parent / "systemctl").read_text())
        gdbus.chmod(0o755)
        self.run_script("uninstall.sh")
        log = self.systemctl_log.read_text()
        self.assertLess(log.index("Service.Restore"), log.index("disable --now"))
        self.assertIn("--user disable --now signifer.service",
                      self.systemctl_log.read_text())
        self.assertFalse(self.app.exists())

    def test_uninstall_restores_even_if_the_service_is_stopped_and_keeps_the_record_if_it_cannot(self):
        tools = self.systemctl_log.with_name("bin")
        (tools / "systemctl").write_text('#!/bin/sh\n[ "$3" != is-active ]\n')
        gdbus, called = tools / "gdbus", self.systemctl_log.with_name("called")
        settings = self.home / SETTINGS
        settings.parent.mkdir(parents=True)
        held = Settings(held=(Scene("a", "A"), Scene("b", "B")))
        for record, works, restores in ((Settings(), True, False), (Settings(charge_full_once=True), True, True),
                                        (Settings(cooling_base="balanced"), True, True), (held, False, True)):
            with self.subTest(record=record):
                self.run_script("install.sh", "--no-start")
                settings.parent.mkdir(exist_ok=True)
                settings.write_text(dump(record))
                called.unlink(missing_ok=True)
                gdbus.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(called))}\n" + (
                    f"echo '{{}}' > {shlex.quote(str(settings))}\n" if works else "exit 1\n"))
                gdbus.chmod(0o755)
                self.run_script("uninstall.sh", "--purge")
                self.assertEqual((called.exists(), settings.exists()), (restores, not works))
                self.assertFalse(self.app.exists())
        self.run_script("uninstall.sh", "--purge")  # again, now without a service that could restore
        self.assertTrue(settings.exists())

    def test_purge_keeps_settings_that_turn_out_to_be_damaged(self):
        tools, settings = self.systemctl_log.with_name("bin"), self.home / SETTINGS
        (tools / "systemctl").write_text('#!/bin/sh\n[ "$3" != is-active ]\n')
        self.run_script("install.sh", "--no-start")
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_text('{"charge_full_once": true')
        where = shlex.quote(str(settings))
        (tools / "gdbus").write_text(f"#!/bin/sh\nmv {where} {where}.bad; echo '{{}}' > {where}\n")  # as the service does
        (tools / "gdbus").chmod(0o755)
        self.run_script("uninstall.sh", "--purge")
        self.assertEqual(settings.with_name("config.json.bad").read_text(), '{"charge_full_once": true')
        self.assertFalse(self.app.exists())

    def test_setup_commands_name_the_folder_it_is_installed_in(self):
        for data, shown in ((self.home / ".local/share", "~/.local/share/signifer"),
                            (self.home / "my data", f"'{self.home}/my data/signifer'")):
            subprocess.run([self.source / "packaging/install.sh", "--no-start"], check=True, capture_output=True,
                           env=self.env | {"XDG_DATA_HOME": str(data)})
            result = subprocess.run([sys.executable, "-c", "from signifer.model import SCRIPTS; print(SCRIPTS)"], check=True,
                                    env=self.env | {"PYTHONPATH": str(data / "signifer")}, cwd="/", capture_output=True, text=True)
            self.assertEqual(result.stdout.strip(), shown)

    def test_purge_without_the_service_keeps_what_still_has_to_be_restored(self):
        settings = self.home / SETTINGS
        for text, kept in (('{"charge_full_once":true}', True), ('{"held":[{},{}]}', True), ("{", True), ("[]", True),
                           ('{"cooling_base":"balanced"}', True), ('{"held":null,"charge_full_once":false}', False)):
            with self.subTest(text):
                self.run_script("install.sh", "--no-start")
                settings.parent.mkdir(parents=True, exist_ok=True)
                settings.write_text(text)
                self.run_script("uninstall.sh", "--no-start", "--purge")
                self.assertEqual(settings.exists(), kept)
        self.assertFalse(self.systemctl_log.exists())


if __name__ == "__main__":
    unittest.main()
