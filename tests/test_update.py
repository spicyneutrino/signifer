"""The updater against a local HTTPS server, with test keys, a temporary HOME and a stand-in for systemctl."""
import gzip
import io
import json
import os
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from signifer import update

REPO = Path(__file__).resolve().parent.parent
OLD, NEW = "7.0.0", "7.1.0"


class Server(ThreadingHTTPServer):
    """Answers with what is in pages: {path: bytes, or a function that writes the answer}."""

    def __init__(self, certificate):
        self.pages, self.requests = {}, []
        super().__init__(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate)
        self.socket = context.wrap_socket(self.socket, server_side=True)
        self.url = f"https://localhost:{self.server_port}"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, *_):
        pass  # clients that hang up are part of the tests


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append((self.path, dict(self.headers)))
        page = self.server.pages.get(self.path)
        if callable(page):
            page(self)
        else:
            self.answer(200 if page is not None else 404, page or b"")

    def answer(self, code, body=b"", **headers):
        self.send_response(code)
        for name, value in ({"Content_Length": len(body)} | headers).items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def pack(entries) -> bytes:
    """entries are (name, bytes) or a finished TarInfo."""
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w:gz") as tar:
        for entry in entries:
            if isinstance(entry, tarfile.TarInfo):
                tar.addfile(entry)
            else:
                name, data = entry
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return result.getvalue()


@unittest.skipUnless(all(map(shutil.which, ("ssh-keygen", "openssl", "git"))), "needs ssh-keygen, openssl and git")
class UpdateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.keys = Path(temporary.name)
        for name in ("key", "other"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", cls.keys / name], check=True)
        pem = cls.keys / "server.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                        "-addext", "subjectAltName=DNS:localhost", "-keyout", pem, "-out", cls.keys / "ca.pem"],
                       check=True, capture_output=True)
        pem.write_text(pem.read_text() + (cls.keys / "ca.pem").read_text())
        cls.server = Server(pem)
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home with space"
        self.app = self.home / ".local/share/signifer"
        self.server.pages, self.server.requests = {}, []

        self.systemctl_log = self.root / "systemctl.log"
        fake = self.root / "bin/systemctl"
        fake.parent.mkdir()
        fake.write_text(f'#!/bin/sh\necho "$@" >> {shlex.quote(str(self.systemctl_log))}\n')
        fake.with_name("gdbus").write_text("#!/bin/sh\necho \"('{}',)\"\n")
        for tool in (fake, fake.with_name("gdbus")):
            tool.chmod(0o755)
        self.temporary = self.root / "tmp"
        self.temporary.mkdir()
        self.env = {"HOME": str(self.home), "PATH": f"{fake.parent}:{os.environ['PATH']}", "TMPDIR": str(self.temporary),
                    "SSL_CERT_FILE": str(self.keys / "ca.pem"), "no_proxy": "localhost"}
        self.home.mkdir()
        self.install(self.source(OLD))

    def source(self, version, key="key"):
        """This checkout as another version, which trusts the test key and asks the test server."""
        folder = self.root / f"source-{version}"
        ignore = shutil.ignore_patterns("__pycache__")
        for name in ("assets", "packaging", "signifer"):
            shutil.copytree(REPO / name, folder / name, ignore=ignore)
        (folder / "signifer/__init__.py").write_text(f'__version__ = "{version}"\n')
        text = (folder / "signifer/update.py").read_text()
        for name, value in (("KEY", (self.keys / f"{key}.pub").read_text().strip()),
                            ("SSH_KEYGEN, BASH, PATH", (shutil.which("ssh-keygen"), "/usr/bin/bash",
                                                        f"{self.root}/bin:/usr/bin")),
                            ("API", self.server.url + "/releases"), ("DOWNLOADS", self.server.url + "/download")):
            text, count = re.subn(f"^{name} = .*$", f"{name} = {value!r}", text, flags=re.MULTILINE)
            self.assertEqual(count, 1)
        (folder / "signifer/update.py").write_text(text)
        return folder

    def install(self, source, *options):
        subprocess.run([source / "packaging/install.sh", "--no-start", *options], env=self.env, check=True,
                       capture_output=True)

    def run_updater(self, *command, app=None, **env):
        """What the user would read, or "" when it worked."""
        result = subprocess.run([sys.executable, "-m", "signifer.update", *command], cwd=self.root,
                                env=self.env | {"PYTHONPATH": str(app or self.app), "PYTHONSAFEPATH": "1"} | env,
                                capture_output=True, text=True, timeout=60)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(bool(result.returncode), bool(result.stderr))
        return result.stderr.strip()

    def version(self):
        return re.search('"(.*)"', (self.app / "signifer/__init__.py").read_text())[1]

    def files(self):
        return {str(p.relative_to(self.home)): p.read_bytes() for p in self.home.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts}

    def sign(self, data, key="key", namespace="signifer-release"):
        return subprocess.run(["ssh-keygen", "-Y", "sign", "-f", self.keys / key, "-n", namespace], input=data,
                              check=True, capture_output=True).stdout

    def offer(self, *versions, **extra):
        self.server.pages["/releases"] = json.dumps([
            {"tag_name": f"v{version}", "draft": False, "prerelease": False, "body": f"News of {version}",
             "assets": [{"name": f"signifer-{version}.tar.gz{end}"} for end in ("", ".sig")]} | extra
            for version in versions]).encode()

    def publish(self, archive, signature=None, version=NEW):
        self.offer(version)
        path = f"/download/v{version}/signifer-{version}.tar.gz"
        self.server.pages[path] = archive
        self.server.pages[path + ".sig"] = self.sign(archive) if signature is None else signature

    def archive(self, version=NEW, change=None, **options):
        source = self.source(version, **options)
        if change:
            change(source)
        return pack((f"signifer-{version}/{p.relative_to(source)}", p.read_bytes())
                    for p in sorted(source.rglob("*")) if p.is_file())

    def found(self):
        return json.loads((self.app / ".updates/found.json").read_text())

    def refuses(self, reason, *command):
        before = self.files()
        self.assertIn(reason, self.run_updater(*(command or ("install", NEW))))
        self.assertEqual(self.files(), before)
        self.assertEqual(list(self.temporary.iterdir()), [])
        self.assertFalse(self.systemctl_log.exists())

    def test_update_replaces_the_old_version(self):
        def change(source):
            (source / "signifer/fresh.py").write_text("")
            (source / "signifer/games.py").unlink(missing_ok=True)
        self.publish(self.archive(change=change))
        self.assertEqual(self.run_updater("check"), "")
        self.assertEqual(self.version(), OLD)
        self.assertEqual(self.run_updater("install", NEW), "")
        self.assertEqual(self.version(), NEW)
        self.assertTrue((self.app / "signifer/fresh.py").exists())
        self.assertIn("--user restart signifer.service", self.systemctl_log.read_text())
        self.assertNotIn("enable --now signifer-update", self.systemctl_log.read_text())
        self.assertEqual(list(self.temporary.iterdir()), [])
        self.assertIn("already installed", self.run_updater("install", NEW))

    def test_only_newer_versions_are_offered(self):
        self.offer(OLD, "6.9.9", "7.0.10", "7.0.9", "8.0.0-beta", "nonsense", "7.0.1\n")
        self.assertEqual(self.run_updater("check"), "")
        self.assertEqual([(r["version"], r["notes"]) for r in self.found()],
                         [("7.0.10", "News of 7.0.10"), ("7.0.9", "News of 7.0.9")])
        for tag in ("7.1.0", "v07.1.0", "v7.1.00", "vv7.1.0"):
            self.offer(NEW, tag_name=tag)
            self.run_updater("check")
            self.assertEqual(self.found(), [], tag)
        for extra in ({"draft": True}, {"prerelease": True}):
            self.offer(NEW, **extra)
            self.run_updater("check")
            self.assertEqual(self.found(), [])
        self.offer(NEW, assets=[], body=None)
        self.run_updater("check")
        self.assertEqual(self.found(), [{"version": NEW, "notes": "", "signed": False}])

    def test_check_that_cannot_save_says_so_in_plain_words(self):
        self.offer(NEW)
        (self.app / ".updates").mkdir(mode=0o500)
        self.assertEqual(self.run_updater("check"), "Signifer’s files could not be changed: Permission denied")

    def test_same_and_older_versions_are_not_installed(self):
        for version in (OLD, "6.9.9", "7.1", "../7.1.0", ""):
            self.refuses("already installed", "install", version)
        self.assertEqual(self.server.requests, [])

    def test_requests_say_nothing_about_the_user(self):
        self.publish(self.archive())
        self.run_updater("check")
        self.run_updater("install", NEW)
        self.assertEqual(len(self.server.requests), 3)
        for _, headers in self.server.requests:
            self.assertEqual(headers.pop("Host").split(":")[0], "localhost")
            self.assertEqual(headers, {"User-Agent": "Signifer", "Accept-Encoding": "identity", "Connection": "close"})

    def test_signature_must_be_right(self):
        archive = self.archive()
        for signature in (b"", b"nonsense", self.sign(archive + b"x"), self.sign(archive, "other"),
                          self.sign(archive, namespace="file")):
            self.publish(archive, signature)
            self.refuses("not signed by Signifer’s maker")

    def test_signed_file_of_another_version_is_refused(self):
        self.publish(self.archive("6.0.0"))  # a real old release under a new name
        self.refuses("does not belong there")
        self.publish(pack([(f"signifer-{NEW}/signifer/__init__.py", b'__version__ = "6.0.0"\n')]))
        self.refuses(f"not version {NEW}")

    def test_download_that_ends_early_or_never_is_refused(self):
        archive = self.archive()
        self.publish(archive)
        path = f"/download/v{NEW}/signifer-{NEW}.tar.gz"
        self.server.pages[path] = lambda h: h.answer(200, archive[:5000], Content_Length=len(archive))
        self.refuses("ended too early")
        self.server.pages[path] = archive[:5000]
        self.refuses("not signed")

        def drip(handler):
            handler.answer(200, b"x", Content_Length=100)
            for _ in range(40):
                handler.wfile.write(b"x")
                handler.wfile.flush()
                if stop.wait(.2):
                    return
        stop = threading.Event()
        self.addCleanup(stop.set)
        self.server.pages["/releases"] = drip
        with mock.patch.dict(os.environ, self.env), mock.patch.multiple(
                update, API=self.server.url + "/releases", REQUEST_S=1), self.assertRaisesRegex(
                update.UpdateError, "Could not reach"):
            update._get(update.API, 1000)

    def test_oversized_files_are_refused(self):
        self.publish(b"x" * (update.MAX_ARCHIVE + 1), b"")
        self.refuses("more data")
        archive = gzip.compress(bytes(update.MAX_UNPACKED + 1))
        self.publish(archive)
        self.refuses("too large")
        self.server.pages["/releases"] = b" " * (update.MAX_LIST + 1)
        self.refuses("more data", "check")

    def test_hostile_archives_are_refused_even_when_signed(self):
        top = f"signifer-{NEW}"

        def special(name, kind, target=""):
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, target
            return info
        sparse = tarfile.TarInfo(f"{top}/sparse")
        sparse.pax_headers = {"GNU.sparse.major": "0", "GNU.sparse.minor": "1", "GNU.sparse.map": "0,0",
                              "GNU.sparse.size": "9999999999999"}
        good = (f"{top}/signifer/__init__.py", f'__version__ = "{NEW}"\n'.encode())
        for bad in (("../escaped", b""), (f"{top}/../../escaped", b""), (f"/{top}/escaped", b""), ("other/file", b""),
                    (f"{top}//x", b""), special(f"{top}/link", tarfile.SYMTYPE, "/etc/passwd"),
                    special(f"{top}/link", tarfile.SYMTYPE, "signifer"),
                    special(f"{top}/link", tarfile.LNKTYPE, f"{top}/signifer/__init__.py"),
                    special(f"{top}/fifo", tarfile.FIFOTYPE), special(f"{top}/device", tarfile.CHRTYPE), sparse):
            with self.subTest(bad=bad):
                self.publish(pack([good, bad]))
                self.refuses("does not belong there")
        sparse.pax_headers = {"GNU.sparse.major": "1", "GNU.sparse.minor": "0", "GNU.sparse.name": "x",
                              "GNU.sparse.realsize": "9"}  # without the map that this kind needs
        for bad in (b"not an archive", pack([good, sparse])):
            self.publish(bad)
            self.refuses("could not be unpacked")
        self.assertEqual(list(self.root.rglob("escaped")), [])

    def test_network_problems_are_explained(self):
        self.refuses("GitHub answered with error 404", "check")
        self.server.pages["/releases"] = lambda h: h.answer(403, X_RateLimit_Remaining="0")
        self.refuses("Try again in an hour", "check")
        self.server.pages["/releases"] = b"<html>"
        self.refuses("could not be read", "check")
        self.server.pages["/releases"] = b'{"message": "hi"}'
        self.refuses("could not be read", "check")
        self.server.pages["/releases"] = lambda h: h.answer(302, Location="http://localhost:1/releases")
        self.refuses("not secure", "check")
        sent = 0

        def endless(handler):
            nonlocal sent
            handler.send_response(302)
            handler.send_header("Location", self.server.url + "/moved")
            handler.end_headers()
            while sent < 50_000_000:
                sent += handler.wfile.write(bytes(100_000))
        self.server.pages |= {"/releases": endless, "/moved": b"[]"}
        self.assertEqual(self.run_updater("check"), "")
        self.assertLess(sent, 20_000_000)
        self.offer(NEW)
        self.assertIn("Could not reach GitHub", self.run_updater("check", SSL_CERT_FILE="/dev/null"))
        self.assertIn("Could not reach GitHub", self.run_updater("check", https_proxy="http://127.0.0.1:1", no_proxy=""))

    def test_missing_ssh_keygen_is_named(self):
        code = self.app / "signifer/update.py"
        for tool in (shutil.which("ssh-keygen"), "/usr/bin/bash"):
            text = code.read_text()
            code.write_text(text.replace(repr(tool), "'/nowhere/tool'"))
            self.assertIn("needs /nowhere/tool", self.run_updater("install", NEW))
            code.write_text(text)
        self.assertEqual(self.server.requests, [])

    def test_failing_installer_keeps_the_old_version(self):
        def fail(source):
            (source / "packaging/install.sh").write_text("echo first >&2; echo 'no space left' >&2; exit 1\n")
        self.publish(self.archive(change=fail))
        self.refuses(f"you still have {OLD}: no space left")

    def test_service_that_does_not_start_is_reported(self):
        self.publish(self.archive())
        systemctl = self.root / "bin/systemctl"
        systemctl.write_text('#!/bin/sh\n[ "$2" != restart ]\n')
        self.assertIn(f"{NEW} is installed, but its service was not restarted", self.run_updater("install", NEW))
        self.assertEqual(self.version(), NEW)

    def test_interrupted_update_is_repaired_by_the_next_one(self):
        source = self.source(NEW)
        installer = (source / "packaging/install.sh").read_text().splitlines()
        first = next(n for n, line in enumerate(installer) if line.startswith("sync "))
        last = next(n for n, line in enumerate(installer) if line.startswith('place "$staging/signifer"'))
        folders = [self.app / "tuned", self.app / "typing",
                   self.home / ".local/share/gnome-shell/extensions/signifer@spicyneutrino.github.io"]
        complete = [{p.relative_to(folder) for p in folder.rglob("*")} for folder in folders]
        self.offer(NEW)
        # Stopped after each step that changes the installed copy, the old version is still named, so it is offered again.
        for line in range(first + 1, last):
            if installer[line].startswith(("rm", "mv", "place")):
                (source / "packaging/broken.sh").write_text("\n".join([*installer[:line + 1], "kill -9 $$"]))
                subprocess.run(["bash", source / "packaging/broken.sh"], env=self.env, capture_output=True)
                self.assertEqual(self.version(), OLD)
                self.assertEqual([{p.relative_to(folder) for p in folder.rglob("*")} for folder in folders], complete)
                self.assertEqual(self.run_updater("check"), "")
                self.assertEqual([r["version"] for r in self.found()], [NEW])
        shutil.rmtree(source)
        self.publish(self.archive())
        self.assertEqual(self.run_updater("install", NEW), "")
        self.assertEqual(self.version(), NEW)
        self.assertEqual(list(self.app.glob(".staging")), [])
        self.assertTrue((self.app / "tuned/signifer-hot/tuned.conf").exists())

    def test_only_one_update_at_a_time(self):
        def pause(source):
            script = source / "packaging/install.sh"
            script.write_text(f"touch '{self.root}/started'; while [ ! -e '{self.root}/go' ]; do sleep .05; done\n"
                              + script.read_text())
        self.publish(self.archive(change=pause))
        first = threading.Thread(target=self.run_updater, args=("install", NEW))
        first.start()
        try:
            while not (self.root / "started").exists():
                self.assertTrue(first.is_alive())
            threading.Timer(1, (self.root / "go").touch).start()
            self.assertIn("already installed", self.run_updater("install", NEW))  # it waited for the first
        finally:
            (self.root / "go").touch()
            first.join()
        self.assertEqual(self.version(), NEW)

    def test_automatic_mode_installs_only_when_that_was_chosen(self):
        self.publish(self.archive())
        self.assertEqual(self.run_updater("auto"), "")
        self.assertEqual(self.server.requests, [])  # automatic checks are off
        self.turn_on_checks()
        self.assertEqual(self.run_updater("auto"), "")
        self.assertEqual((self.version(), self.found()[0]["version"]), (OLD, NEW))
        (self.app / ".updates/install").touch()
        self.assertEqual(self.run_updater("auto"), "")
        self.assertEqual(self.version(), NEW)
        self.assertTrue((self.app / ".updates/install").exists())
        self.assertEqual(self.run_updater("auto"), "")

    def while_downloading(self, act, *command):
        """What the user reads when act() happens after the download began and before it is installed."""
        path, waiting, go, result = f"/download/v{NEW}/signifer-{NEW}.tar.gz.sig", threading.Event(), threading.Event(), []
        signature = self.server.pages[path]

        def pause(handler):
            waiting.set()
            go.wait(30)
            handler.answer(200, signature)
        self.server.pages[path] = pause
        updater = threading.Thread(target=lambda: result.append(self.run_updater(*command)))
        updater.start()
        try:
            self.assertTrue(waiting.wait(30))
            act()
        finally:
            go.set()
            updater.join()
        return result[0]

    def test_newer_version_installed_during_a_download_stays(self):
        self.publish(self.archive())
        newer = self.source("7.2.0")
        self.assertIn("7.2.0 is already installed", self.while_downloading(lambda: self.install(newer), "install", NEW))
        self.assertEqual(self.version(), "7.2.0")

    def test_app_removed_during_a_download_stays_removed(self):
        self.publish(self.archive())
        self.assertIn("Only a copy installed", self.while_downloading(lambda: subprocess.run(
            [self.root / f"source-{OLD}/packaging/uninstall.sh", "--no-start"], env=self.env, check=True,
            capture_output=True), "install", NEW))
        self.assertEqual(self.files(), {})

    def test_automatic_update_turned_off_during_the_download_is_not_installed(self):
        archive = self.archive()
        self.publish(archive)
        self.turn_on_checks()
        flag = self.app / ".updates/install"
        flag.parent.mkdir()
        flag.touch()
        link = next(self.home.rglob("timers.target.wants/*"))
        self.assertEqual(self.while_downloading(link.unlink, "auto"), "")
        self.assertEqual(self.version(), OLD)
        self.turn_on_checks()
        self.publish(archive)
        self.assertEqual(self.while_downloading(flag.unlink, "auto"), "")
        self.assertEqual(self.version(), OLD)

    def test_linked_state_folder_is_refused(self):
        other = self.root / "other"
        (other / "work").mkdir(parents=True)
        (other / "work/mine").write_text("mine")
        (self.app / ".updates").symlink_to(other)
        self.publish(self.archive())
        for command in (("check",), ("install", NEW)):
            self.assertIn("is a link", self.run_updater(*command))
        self.assertEqual([p.name for p in other.rglob("*")], ["work", "mine"])
        self.assertEqual(self.version(), OLD)

    def test_installer_gets_only_what_it_needs(self):
        def show(source):
            (source / "packaging/install.sh").write_text(f"/usr/bin/env > '{self.root}/env'; exit 1\n")
        self.publish(self.archive(change=show))
        self.run_updater("install", NEW, BASH_ENV="/nowhere", SECRET="x", XDG_RUNTIME_DIR="/nowhere")
        names = {line.split("=")[0] for line in (self.root / "env").read_text().splitlines()}
        self.assertEqual(names - {"PWD", "SHLVL", "_"},
                         {"HOME", "PATH", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "SIGNIFER_LOCK"})

    def answers(self, script):
        """What GetState says, as a shell script that prints it. Each question is in the systemctl log."""
        gdbus, sleep = self.root / "bin/gdbus", self.root / "bin/sleep"
        gdbus.write_text(f"#!/bin/sh\necho gdbus >> {shlex.quote(str(self.systemctl_log))}\n"
                         f"asked=$(grep -c gdbus {shlex.quote(str(self.systemctl_log))})\n{script}\n")
        sleep.write_text("#!/bin/sh\n")
        for tool in (gdbus, sleep):
            tool.chmod(0o755)

    BUSY, IDLE = """echo '("{\\"busy\\": true}",)'""", """echo "('{\\"busy\\": false}',)\""""

    def test_service_is_not_restarted_in_the_middle_of_a_change(self):
        self.answers(f"case $asked in 1|2|4) {self.BUSY};; *) {self.IDLE};; esac")  # another one begins meanwhile
        self.publish(self.archive())
        self.assertEqual(self.run_updater("install", NEW), "")
        log = self.systemctl_log.read_text()
        self.assertEqual(log.count("gdbus"), 5)
        self.assertLess(log.rindex("gdbus"), log.index("restart signifer.service"))
        self.assertLess(log.index("enable signifer.service"), log.rindex("gdbus"))  # asked right before the restart

    def test_nothing_changes_while_a_password_prompt_stays_open(self):
        self.answers(self.BUSY)
        self.publish(self.archive())
        before = self.files()
        self.assertIn("nothing was changed, because Signifer is still busy", self.run_updater("install", NEW))
        self.assertEqual(self.files(), before)
        self.assertNotIn("restart", self.systemctl_log.read_text())

    def test_password_prompt_that_opens_during_the_update_is_left_alone(self):
        self.answers(f"case $asked in 1) {self.IDLE};; *) {self.BUSY};; esac")
        self.publish(self.archive())
        self.assertIn("is installed, but its service was not restarted", self.run_updater("install", NEW))
        self.assertEqual(self.version(), NEW)
        self.assertNotIn("restart signifer", self.systemctl_log.read_text())

    def test_one_missing_answer_is_not_idle_but_a_service_that_hangs_can_be_updated(self):
        self.answers(f"case $asked in 1|3) exit 1;; 2) {self.BUSY};; *) {self.IDLE};; esac")
        self.publish(self.archive())
        self.assertEqual(self.run_updater("install", NEW), "")
        self.assertEqual(self.systemctl_log.read_text().count("gdbus"), 5)
        self.answers("exit 1")
        self.publish(self.archive("7.9.0"), version="7.9.0")
        self.assertEqual(self.run_updater("install", "7.9.0"), "")

    def test_name_of_a_scene_does_not_look_busy(self):
        self.answers("""echo '("{\\"busy\\": false, \\"scenes\\": [\\"busy\\\\\\": true\\"]}",)'""")
        self.publish(self.archive())
        self.assertEqual(self.run_updater("install", NEW), "")
        self.assertEqual(self.systemctl_log.read_text().count("gdbus"), 2)

    def test_automatic_update_turned_off_while_it_waits_for_the_service_is_not_installed(self):
        self.publish(self.archive())
        self.turn_on_checks()
        flag = self.app / ".updates/install"
        flag.parent.mkdir()
        flag.touch()
        self.answers(f"if [ $asked = 1 ]; then {self.BUSY}; else rm -f {shlex.quote(str(flag))}; {self.IDLE}; fi")
        self.assertIn("automatic updates were turned off", self.run_updater("auto"))
        self.assertEqual(self.version(), OLD)

    def turn_on_checks(self):
        timer = self.home / ".config/systemd/user/timers.target.wants" / update.TIMER
        timer.parent.mkdir(parents=True, exist_ok=True)
        timer.touch()

    def test_other_copies_never_connect(self):
        self.publish(self.archive())
        for command in (("check",), ("install", NEW), ("auto",)):
            self.turn_on_checks()
            self.assertIn("Only a copy installed", self.run_updater(*command, app=self.root / f"source-{OLD}"))
        self.assertEqual(self.server.requests, [])
        with mock.patch.object(update, "APP", Path("/usr/share/signifer")):
            for command in (update.check, lambda: update.install("999.0.0")):
                with self.assertRaisesRegex(update.UpdateError, "came from a package"):
                    command()

    def test_uninstall_removes_what_updates_left(self):
        self.offer(NEW)
        self.run_updater("check")
        (self.app / ".updates/install").touch()
        stamp = self.home / ".local/share/systemd/timers/stamp-signifer-update.timer"
        stamp.parent.mkdir()
        stamp.touch()
        subprocess.run([self.root / f"source-{OLD}/packaging/uninstall.sh"], env=self.env, check=True, capture_output=True)
        self.assertEqual(self.files(), {})
        self.assertIn("--user disable --now signifer-update.timer", self.systemctl_log.read_text())

    def test_release_script_makes_what_an_installed_copy_accepts(self):
        source = self.source(NEW)
        git = ["git", "-C", source, "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
        for command in (("init", "-q"), ("add", "."), ("commit", "-qm", "x")):
            subprocess.run([*git, *command], check=True)
        out = self.root / "out"
        out.mkdir()

        def release(key):
            return subprocess.run([source / "packaging/release.sh", self.keys / key, out], capture_output=True, text=True)
        self.assertIn("not signed", release("other").stderr)
        self.assertEqual(list(out.iterdir()), [])
        for _ in range(2):  # it can be repeated
            result = release("key")
            self.assertEqual(result.returncode, 0, result.stderr)
        archive = out / f"signifer-{NEW}.tar.gz"
        self.publish(archive.read_bytes(), Path(f"{archive}.sig").read_bytes())
        self.assertEqual(self.run_updater("install", NEW), "")
        self.assertEqual(self.version(), NEW)
        (source / "signifer/cli.py").write_text("")
        self.assertIn("commit your changes", release("key").stderr)

        def commit():
            for command in (("add", "-A"), ("commit", "-qm", "x")):
                subprocess.run([*git, *command], check=True)
        (source / "packaging/install.sh").rename(source / "install.sh")
        commit()
        self.assertIn("has no packaging/install.sh", release("key").stderr)
        (source / "install.sh").rename(source / "packaging/install.sh")
        (source / "big").write_bytes(os.urandom(update.MAX_ARCHIVE))
        commit()
        self.assertIn("too large", release("key").stderr)
        self.assertEqual(list(out.iterdir()), [])


class KnownTest(unittest.TestCase):
    def test_a_damaged_list_counts_as_none(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(update, "APP", Path(folder)):
            (Path(folder) / ".updates").mkdir()
            good = {"version": NEW, "notes": "News", "signed": True}
            for found, expected in ((good, [good]), ({}, []), (1, []), ({"version": NEW}, []), (good | {"version": "x"}, []),
                                    (good | {"version": 1}, []), (good | {"notes": 1}, []), (good | {"signed": None}, [])):
                update.state_file("found.json").write_text(json.dumps([found]))
                self.assertEqual(update.known(), expected, found)
            for text in ("null", "1", "{", '"text"', '{"a": 1}'):
                update.state_file("found.json").write_text(text)
                self.assertEqual(update.known(), [], text)


class OutdatedTest(unittest.TestCase):
    def test_helpers_that_differ_are_named(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def add(target, text):
                (root / target).parent.mkdir(parents=True, exist_ok=True)
                (root / target).write_text(text)
            with mock.patch.object(update, "APP", REPO / "packaging"):
                self.assertEqual(update.outdated(root), [])  # nothing was set up
                for _, _, files in update.HELPERS:
                    for target, original in files.items():
                        add(target, (REPO / "packaging" / original).read_text().replace("@USER@", "1000"))
                self.assertEqual(update.outdated(root), [])
                for target, command in (("usr/local/libexec/signifer-helper", "setup-advanced.sh"),
                                        ("etc/tuned/profiles/signifer-hot/tuned.conf", "setup-cooling.sh"),
                                        ("etc/systemd/system/signifer-typing.socket", "setup-typing.sh"),
                                        ("etc/udev/rules.d/93-signifer-private-keyboard.rules",
                                         "setup-typing.sh --private")):
                    current = (root / target).read_text()
                    add(target, "old")
                    self.assertEqual([c for _, c in update.outdated(root)], [f"sudo ~/.local/share/signifer/{command}"])
                    add(target, current)
                (root / "etc/tuned/profiles/signifer-hot/tuned.conf").unlink()
                self.assertEqual(len(update.outdated(root)), 1)
            with mock.patch.object(update, "APP", root / "nothing"):  # a package keeps some of them elsewhere
                self.assertEqual(update.outdated(root), [])


if __name__ == "__main__":
    unittest.main()
