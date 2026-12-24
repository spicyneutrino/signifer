"""The helper that runs as root, and the service side that starts it. Never touches the real /sys."""
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gi.repository import GLib

from signifer.service import advanced

HELPER = Path(__file__).parent.parent / "packaging/signifer-helper"
loader = importlib.machinery.SourceFileLoader("helper", str(HELPER))
helper = importlib.util.module_from_spec(importlib.util.spec_from_loader("helper", loader))
sys.dont_write_bytecode, before = True, sys.dont_write_bytecode
loader.exec_module(helper)
sys.dont_write_bytecode = before
LIMITS = {"ppt_pl1_spl": (70, 50, 115), "ppt_pl2_sppt": (119, 60, 167), "gpu_nv_ctgp": (60, 55, 115),
          "cpu_temp": (97, 85, 97), "gpu_temp": (87, 75, 87)}


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.profile = "sys/firmware/acpi/platform_profile"
        self.vpc = "sys/bus/platform/drivers/ideapad_acpi/VPC2004:00/"
        self.charge = "sys/class/power_supply/BAT1/charge_types"
        self.handler = "sys/class/platform-profile/platform-profile-0/"
        files = {self.handler + "name": "lenovo-wmi-gamezone", "sys/class/dmi/id/product_name": "83DG", self.profile: "performance",
                 self.profile + "_choices": "low-power balanced performance max-power custom",
                 "sys/class/power_supply/AC/type": "Mains", "sys/class/power_supply/AC/online": "1",
                 "sys/class/power_supply/BAT1/type": "Battery", self.charge: "Fast [Standard] Long_Life",
                 self.vpc + "fn_lock": "1", self.vpc + "usb_charging": "0"}
        for name, (default, low, high) in LIMITS.items():
            files |= {self.limit(name, kind): str(value) for kind, value in
                      (("current", default), ("default", default), ("min", low), ("max", high))}
        for path, text in files.items():
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            self.write(path, text)

    def limit(self, name, kind="current"):
        return f"sys/class/firmware-attributes/lenovo-wmi-other-0/attributes/{name}/{kind}_value"

    def write(self, path, text): (self.root / path).write_text(text + "\n")
    def read(self, path): return (self.root / path).read_text().strip()

    def everything(self):
        return {path: path.read_text() for path in self.root.rglob("*") if path.is_file()}


class Kernel(helper.Laptop):
    """Refuses what the real drivers refuse: see platform_profile.c and lenovo/wmi-other.c."""
    def run(self, arguments):
        real, profile = Path.write_text, self._profile

        def write(path, text, *args):
            if path == profile and text == "custom":
                raise OSError(22, "Invalid argument")
            if path.name == "current_value" and profile.read_text().strip() != "custom":
                raise OSError(16, "Device or resource busy")
            return real(profile if path.name == "profile" else path, text, *args)
        with mock.patch.object(Path, "write_text", write):
            super().run(arguments)


class HelperTest(Files):
    def setUp(self):
        super().setUp()
        self.write(self.handler + "profile", "")

    def run_helper(self, *arguments):
        Kernel(self.root).run(list(arguments))

    def test_others_cannot_write_to_what_it_makes_whatever_the_callers_umask(self):
        self.addCleanup(os.umask, os.umask(0))
        with mock.patch.object(helper, "Laptop", lambda: Kernel(self.root)), \
                mock.patch.object(sys, "argv", ["signifer-helper", "fn_lock=0"]):
            self.assertEqual(helper.main(), 0)
        for path in ("var/lib/signifer", "var/lib/signifer/original.json"):
            self.assertEqual((self.root / path).stat().st_mode & 0o022, 0, path)

    def test_a_link_left_in_a_folder_that_was_open_is_not_followed(self):
        folder = self.root / "var/lib/signifer"
        folder.mkdir(parents=True)
        folder.chmod(0o777)
        self.write("victim", "important")
        (folder / "original.new").symlink_to(self.root / "victim")
        self.run_helper("fn_lock=0")
        self.assertEqual(self.read("victim"), "important")
        self.assertEqual(folder.stat().st_mode & 0o777, 0o755)
        self.assertEqual(self.read("var/lib/signifer/original.json"), '{"fn_lock": "1"}')

    def test_anything_unexpected_is_refused_before_any_write(self):
        before = self.everything()
        for arguments in ((), ("reset", "x"), ("mode=turbo",), ("mode=max-power", "ppt_pl1_spl=60"), ("mode",),
                          ("mode=custom", "ppt_pl1_spl=116"), ("mode=custom", "ppt_pl1_spl=49"),
                          ("mode=custom", "ppt_pl1_spl=-1"), ("mode=custom", "ppt_pl1_spl= 60"),
                          ("mode=custom", "ppt_pl1_spl=٦٠"), ("mode=custom", "ppt_pl1_spl="),
                          ("mode=custom", "ppt_pl1_spl=6e1"), ("mode=custom", "cpu_temp=98"),
                          ("mode=custom", "ppt_pl1_spl=100", "ppt_pl2_sppt=90"),
                          ("mode=custom", "../../x=1"), ("mode=custom", "ppt_pl1_tau=1"),
                          ("mode=custom", "cpu_temp=90", "cpu_temp=91"), ("ppt_pl1_spl=60",),
                          ("fn_lock=2",), ("fn_lock=1", "usb_charging=1"), ("../fn_lock=1",)):
            with self.subTest(arguments), self.assertRaises(helper.Refused):
                self.run_helper(*arguments)
        self.assertEqual(self.everything(), before)

    def test_more_power_needs_the_charger_and_this_laptop(self):
        for path, text in (("sys/class/power_supply/AC/online", "0"), ("sys/class/dmi/id/product_name", "82XX"),
                           (self.profile + "_choices", "balanced")):
            good = self.read(path)
            self.write(path, text)
            for mode in ("max-power", "custom"):
                with self.subTest(path=path, mode=mode), self.assertRaises(helper.Refused):
                    self.run_helper(f"mode={mode}")
            self.write(path, good)
        self.assertEqual(self.read(self.profile), "performance")

    def test_custom_sets_the_given_limits_and_defaults_for_the_rest(self):
        self.write(self.limit("gpu_nv_ctgp"), "100")
        self.run_helper("mode=custom", "ppt_pl1_spl=90", "cpu_temp=90")
        self.assertEqual((self.read(self.profile), *(self.read(self.limit(name)) for name in LIMITS)),
                         ("custom", "90", "119", "60", "90", "87"))

    def test_failure_in_the_middle_goes_back(self):
        laptop, working = Kernel(self.root), helper.Laptop._write

        def fail(self, limits):
            working(self, {name: value for name, value in limits.items() if name != "ppt_pl2_sppt"})
            if "ppt_pl2_sppt" in limits:
                raise OSError(16, "busy")
        laptop._write = fail.__get__(laptop)
        with self.assertRaises(OSError):
            laptop.run(["mode=custom", "ppt_pl1_spl=90"])
        self.assertEqual(self.read(self.profile), "performance")
        self.assertEqual([self.read(self.limit(name)) for name in LIMITS], [str(LIMITS[name][0]) for name in LIMITS])

    def test_reset_restores_what_was_there_before(self):
        self.run_helper("mode=custom", "ppt_pl1_spl=90", "gpu_temp=80")
        self.run_helper("fn_lock=0")
        self.run_helper("fn_lock=1")
        self.run_helper("fn_lock=0")
        self.run_helper("usb_charging=1")
        self.write(self.charge, "[Fast] Standard Long_Life")
        self.run_helper("reset")
        self.assertEqual([self.read(self.limit(name)) for name in LIMITS], [str(LIMITS[name][0]) for name in LIMITS])
        self.assertEqual((self.read(self.profile), self.read(self.vpc + "fn_lock"), self.read(self.vpc + "usb_charging"),
                          self.read(self.charge)), ("balanced", "1", "0", "Standard"))
        self.assertEqual(list((self.root / "var/lib/signifer").iterdir()), [])

    def test_reset_clears_limits_kept_after_leaving_custom(self):
        self.run_helper("mode=custom", "ppt_pl1_spl=60")
        for mode, after in (("performance", "performance"), ("max-power", "balanced")):
            with self.subTest(mode):
                self.write(self.profile, mode)
                self.write(self.limit("ppt_pl1_spl"), "60")
                self.run_helper("reset")
                self.assertEqual((self.read(self.limit("ppt_pl1_spl")), self.read(self.profile)), ("70", after))

    def test_reset_on_battery_never_enters_custom_and_restores_the_rest(self):
        self.run_helper("mode=custom", "ppt_pl1_spl=60")
        self.run_helper("fn_lock=0")
        self.write("sys/class/power_supply/AC/online", "0")
        self.write(self.profile, "performance")
        entered = []
        with mock.patch.object(Kernel, "_enter_custom", lambda _: entered.append(True)), \
                self.assertRaisesRegex(helper.Refused, "limits were not reset. Plug in the charger"):
            self.run_helper("reset")
        self.assertEqual((entered, self.read(self.profile), self.read(self.vpc + "fn_lock")), ([], "performance", "1"))
        self.write("sys/class/power_supply/AC/online", "1")
        self.run_helper("reset")
        self.assertEqual(self.read(self.limit("ppt_pl1_spl")), "70")

    def test_damaged_record_does_not_break_anything(self):
        record = "var/lib/signifer/original.json"
        for text in ("", '{"fn_lock": "1"', "[]"):
            with self.subTest(text):
                (self.root / record).parent.mkdir(parents=True, exist_ok=True)
                self.write(record, text)
                self.run_helper("fn_lock=0")
                self.run_helper("fn_lock=1")
                self.run_helper("reset")

    def test_reset_restores_the_rest_when_one_part_is_missing(self):
        for missing, error in ((self.charge, helper.Refused), (self.limit("cpu_temp", "default"), OSError)):
            with self.subTest(missing):
                self.run_helper("fn_lock=0")
                text = self.read(missing)
                (self.root / missing).unlink()
                with self.assertRaises(error):
                    self.run_helper("reset")
                self.assertEqual(self.read(self.vpc + "fn_lock"), "1")
                self.write(missing, text)

    def test_reset_without_changes_writes_nothing(self):
        before = self.everything()
        self.run_helper("reset")
        self.assertEqual(self.everything(), before)

    def test_fast_charging_never_ends_the_charge_limit(self):
        self.write(self.charge, "Fast Standard [Long_Life]")
        before = self.everything()
        with self.assertRaisesRegex(helper.Refused, "charge limit"):
            self.run_helper("fast_charging=1")
        self.run_helper("fast_charging=0")
        self.assertEqual(self.everything(), before)
        self.write(self.charge, "Fast [Standard] Long_Life")
        self.run_helper("fast_charging=1")
        self.assertEqual(self.read(self.charge), "Fast")

    def test_both_sides_know_the_same_limits(self):
        self.assertEqual(helper.LIMITS, advanced.LIMITS)


class AdvancedTest(Files):
    def change(self, script, data):
        """Runs a stand-in for pkexec and the helper, and returns the error."""
        service, result = advanced.Advanced(self.root, ("/usr/bin/bash", "-c", script, "bash")), []
        service.change(data, result.append)
        self.assertTrue(service.busy)
        while not result:
            GLib.MainContext.default().iteration(True)
        self.assertFalse(service.busy)
        return result[0]

    def test_state(self):
        service = advanced.Advanced(self.root, (str(HELPER),))
        state = service.state()
        self.assertEqual((state["available"], state["mode"], state["fast_charging"], state["fn_lock"],
                          state["usb_charging"]), (True, None, False, True, False))
        self.assertEqual(state["limits"]["cpu_temp"], {"value": 97, "default": 97, "min": 85, "max": 97})
        self.write(self.profile, "custom")
        self.assertEqual(service.state()["mode"], "custom")
        self.assertTrue(state["supported"])
        self.write("sys/class/dmi/id/product_name", "82WM")
        self.assertFalse(service.state()["supported"])
        empty = advanced.Advanced(self.root / "nothing", ("/nonexistent",)).state()
        self.assertEqual((empty["available"], empty["limits"], empty["fn_lock"]), (False, {}, None))

    def test_results_and_refusals_come_back(self):
        out = self.root / "out"
        self.assertIsNone(self.change(f'echo "$@" > {out}', {"mode": "custom", "limits": {"cpu_temp": 90}}))
        self.assertEqual(out.read_text(), "mode=custom cpu_temp=90\n")
        self.assertIsNone(self.change(f'echo "$@" > {out}', {"fn_lock": False}))
        self.assertEqual(out.read_text(), "fn_lock=0\n")
        self.assertEqual(self.change("echo no >&2; exit 1", {"reset": True}), "no")
        for code in (126, 127):
            self.assertIn("not approved", self.change(f"echo Error >&2; exit {code}", {"reset": True}))

    def test_bad_input_never_starts_anything(self):
        service = advanced.Advanced(self.root, ("/nonexistent",))
        for bad in (None, {}, [], {"reset": False}, {"reset": True, "x": 1}, {"mode": "turbo"}, {"mode": "custom"},
                    {"mode": "custom", "limits": {"x": 1}}, {"mode": "custom", "limits": {"cpu_temp": "90"}},
                    {"mode": "custom", "limits": {"cpu_temp": True}}, {"fn_lock": 1}, {"fn_lock": True, "x": 1}):
            with self.subTest(bad), self.assertRaises(ValueError):
                service.change(bad, self.fail)


if __name__ == "__main__":
    unittest.main()
