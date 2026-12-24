import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from signifer.service import gpu

APPS = {"org.mozilla.firefox.desktop": "Firefox", "my-game.desktop": "My Game", "org.gnome.Nautilus.desktop": "Files"}


class FakeApp:
    def __init__(self, name): self.get_name = lambda: name

    @classmethod
    def new(cls, desktop_id):
        if desktop_id not in APPS:
            raise TypeError("constructor returned NULL")
        return cls(APPS[desktop_id])


class GpuUsersTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for node, vendor in (("renderD128", "0x8086"), ("renderD129", "0x10de")):
            self.write(f"sys/class/drm/{node}/device/vendor", vendor)
        patcher = patch.object(gpu.GioUnix, "DesktopAppInfo", FakeApp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n")

    def run_process(self, pid, name, *devices, unit="session.slice/other.service"):
        self.write(f"proc/{pid}/comm", name)
        self.write(f"proc/{pid}/cgroup", f"0::/user.slice/user@1000.service/{unit}")
        (self.root / f"proc/{pid}/fd").mkdir()
        for number, device in enumerate(("/dev/null", "socket:[1]", *devices)):
            (self.root / f"proc/{pid}/fd/{number}").symlink_to(device)

    def users(self): return gpu.gpu_users(self.root)

    def test_only_processes_holding_the_nvidia_gpu(self):
        self.run_process(1, "zed", "/dev/nvidia0")
        self.run_process(2, "Blender", "/dev/dri/renderD129")
        self.run_process(3, "intel-only", "/dev/dri/renderD128")
        self.run_process(4, "idle")
        self.run_process(5, "zed", "/dev/nvidia0", "/dev/dri/renderD129")
        self.assertEqual(self.users(), ["Blender", "zed"])

    def test_uses_the_names_gnome_shows(self):
        self.run_process(1, "RDD Process", "/dev/nvidia0", unit="app.slice/app-flatpak-org.mozilla.firefox-39.scope")
        self.run_process(2, "game.x86_64", "/dev/nvidia0", unit=r"app.slice/app-gnome-my\x2dgame-7.scope")
        self.run_process(3, "nautilus", "/dev/nvidia0", unit="app.slice/dbus-:1.2-org.gnome.Nautilus@12.service")
        self.run_process(4, "tool", "/dev/nvidia0", unit="app.slice/app-not.installed-8.scope")
        self.assertEqual(self.users(), ["Files", "Firefox", "My Game", "tool"])

    def test_leaves_out_the_desktop(self):
        for pid, name in enumerate(("gnome-shell", "Xwayland", "xdg-desktop-por")):
            self.run_process(pid, name, "/dev/nvidia0")
        self.assertEqual(self.users(), [])

    def test_processes_that_end_or_belong_to_others(self):
        (self.root / "proc/1").mkdir(parents=True)
        self.run_process(2, "zed", "/dev/nvidia0")
        self.run_process(3, "gone", "/dev/nvidia0")
        (self.root / "proc/3/comm").unlink()
        self.assertEqual(self.users(), ["zed"])

    def test_names_that_are_not_utf_8(self):
        self.run_process(1, "zed", "/dev/nvidia0")
        (self.root / "proc/1/cgroup").write_bytes(b"0::/user.slice/caf\xe9.scope\n")
        self.assertEqual(self.users(), ["zed"])

    def test_no_gpu_and_no_processes(self):
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(gpu.gpu_users(Path(empty)), [])


if __name__ == "__main__":
    unittest.main()
