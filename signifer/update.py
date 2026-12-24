"""Updates a copy made by packaging/install.sh. python3 -m signifer.update check | install X.Y.Z | auto | verify FILE

The window and signifer-update.timer run this as a process of its own, because installing restarts the service.
A release has signifer-X.Y.Z.tar.gz and its signature, signifer-X.Y.Z.tar.gz.sig. The version is part of what is
signed: it is the top folder in the archive and in signifer/__init__.py. packaging/release.sh makes both files."""
import fcntl
import gzip
import io
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import zlib
from contextlib import contextmanager
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from gi.repository import GLib

from . import __version__
from .model import SCRIPTS
from .service.config import save

APP = Path(__file__).parents[1]  # holds the signifer package, and what the setup scripts copy
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGCF4MCxzc1YW0x7D0Caj9wYNXK6Z2D/68I+fe8Vdt4/ signifer-release"
NAMESPACE = "signifer-release"
API = "https://api.github.com/repos/spicyneutrino/signifer/releases?per_page=100"  # shortcut: one page of releases
DOWNLOADS = "https://github.com/spicyneutrino/signifer/releases/download"
TIMER = "signifer-update.timer"
SSH_KEYGEN, BASH, PATH = "/usr/bin/ssh-keygen", "/usr/bin/bash", "/usr/bin"  # not whatever the user's own PATH has
SESSION = "HOME", "LANG", "LC_ALL", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"  # for install.sh
ESSENTIAL = "packaging/install.sh", "signifer/update.py", "signifer/service/__main__.py", "signifer/ui/__main__.py"

SILENCE_S, REQUEST_S = 20, 300  # the longest wait for the next bytes, and for a whole answer
MAX_LIST, MAX_ARCHIVE, MAX_SIGNATURE, MAX_UNPACKED = 5_000_000, 20_000_000, 10_000, 100_000_000  # bytes
MAX_NOTES = 10_000  # characters for each release

TYPING = "usr/local/libexec/signifer-typing"
HELPERS = (  # what it is, its setup script, and {installed file: the file it is a copy of}
    ("The advanced settings helper", "setup-advanced.sh", {"usr/local/libexec/signifer-helper": "signifer-helper"}),
    ("The Smart Cooling setup", "setup-cooling.sh", {
        f"etc/tuned/profiles/{name}/tuned.conf": f"tuned/{name}/tuned.conf" for name in ("signifer-warm", "signifer-hot")}),
    ("The typing reader", "setup-typing.sh", {
        TYPING: "typing/signifer-typing",
        "etc/systemd/system/signifer-typing.service": "typing/signifer-typing.service",
        "etc/systemd/system/signifer-typing.socket": "typing/signifer-typing.socket"}),
    ("The private keyboard rule", "setup-typing.sh --private", {
        "etc/udev/rules.d/93-signifer-private-keyboard.rules": "typing/93-signifer-private-keyboard.rules"}),
)


class UpdateError(Exception):
    """The message is shown to the user."""


def numbers(version: str) -> tuple[int, ...] | None:
    """For comparing. None when it is not a plain X.Y.Z."""
    return tuple(map(int, version.split("."))) if re.fullmatch(r"(0|[1-9][0-9]{0,4})(\.(0|[1-9][0-9]{0,4})){2}", version) else None


def installed() -> str:
    """The version on disk, which is newer than the running one after an update."""
    return _version_in(APP) or __version__


def _version_in(folder: Path) -> str | None:
    try:
        match = re.fullmatch(r'__version__ = "([0-9.]+)"\n', (folder / "signifer/__init__.py").read_text())
    except (OSError, UnicodeDecodeError):
        return None
    return match[1] if match and numbers(match[1]) else None


def refusal() -> str | None:
    """Why this copy does not update itself. None for a copy made by install.sh, which has its unit beside it."""
    if APP.is_relative_to("/usr"):
        return "This copy came from a package. Update it the way you installed it"
    if (APP / ".updates").is_symlink():
        return "This copy does not update itself, because its .updates folder is a link to another one"
    if (APP.parent / "systemd/user/signifer.service").is_file() and os.access(APP, os.W_OK):
        return None
    return "Only a copy installed with packaging/install.sh can update itself"


def state_file(name: str) -> Path:
    """"found.json" is the result of the last check. "install" exists when new versions are installed automatically."""
    return APP / ".updates" / name


def checks_daily() -> bool:
    return (Path(GLib.get_user_config_dir()) / "systemd/user/timers.target.wants" / TIMER).exists()


def known() -> list[dict]:
    """Newer versions the last check found, newest first: {"version", "notes", "signed": has the files to update}."""
    try:
        return [release for release in json.loads(state_file("found.json").read_text())
                if numbers(release["version"]) > numbers(installed())
                and type(release["notes"]) is str and type(release["signed"]) is bool]
    except (OSError, ValueError, KeyError, TypeError):  # damaged, and the next check replaces it
        return []


def offered(releases: list[dict]) -> str | None:
    return next((release["version"] for release in releases if release["signed"]), None)


def outdated(root: Path = Path("/")) -> list[tuple[str, str]]:
    """What the user once set up as root and this version ships differently, with the command that updates it."""
    def differs(copy, original):
        try:
            copy, original = (root / copy).read_text(), (APP / original).read_text()
        except (OSError, UnicodeDecodeError):
            return (APP / original).exists() and not (root / copy).exists()
        return not re.fullmatch(re.escape(original).replace("@USER@", "[0-9]+"), copy)
    return [(name, f"sudo {SCRIPTS}/{script}") for name, script, files in HELPERS
            if any((root / copy).exists() for copy in files) and any(differs(*pair) for pair in files.items())]


class _HTTPSOnly(HTTPRedirectHandler):
    def redirect_request(self, request, answer, code, message, headers, url):
        if not url.startswith("https://"):
            raise UpdateError("The download was sent to an address that is not secure, so it was stopped")
        answer.close()  # or urllib would read all of it, whatever its size
        return super().redirect_request(request, answer, code, message, headers, url)


def _get(url: str, limit: int) -> bytes:
    def late(*_):
        raise TimeoutError
    signal.signal(signal.SIGALRM, late)
    signal.alarm(REQUEST_S)
    try:
        with build_opener(_HTTPSOnly).open(Request(url, headers={"User-Agent": "Signifer"}), timeout=SILENCE_S) as answer:
            data = answer.read(limit + 1)
            length = answer.headers.get("Content-Length")
    except HTTPError as error:
        if error.code in (403, 429):
            raise UpdateError("GitHub takes no more requests from your network for now. Try again in an hour") from error
        raise UpdateError(f"GitHub answered with error {error.code}. Try again later") from error
    except (OSError, HTTPException) as error:
        raise UpdateError("Could not reach GitHub. Check your internet connection") from error
    finally:
        signal.alarm(0)
    if len(data) > limit:
        raise UpdateError("GitHub sent more data than a release can have, so it was stopped")
    if length is not None and length != str(len(data)):
        raise UpdateError("The download ended too early. Try again")
    return data


def _need_own_copy():
    if problem := refusal():
        raise UpdateError(problem)


def check() -> list[dict]:
    _need_own_copy()
    now, found = numbers(installed()), []
    try:
        for release in json.loads(_get(API, MAX_LIST)):
            tag = release["tag_name"]
            version = tag.removeprefix("v")
            if release["draft"] or release["prerelease"] or tag == version or not numbers(version) or numbers(version) <= now:
                continue
            files = {asset["name"] for asset in release["assets"]}
            found.append({"version": version, "notes": (release["body"] or "")[:MAX_NOTES],
                          "signed": {_archive(version), _archive(version) + ".sig"} <= files})
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise UpdateError("GitHub’s list of releases could not be read") from error
    found.sort(key=lambda release: numbers(release["version"]), reverse=True)
    with _alone():
        _need_own_copy()  # it can be gone since
        save(state_file("found.json"), json.dumps(found))
    return found


def _archive(version):
    return f"signifer-{version}.tar.gz"


def _need_tools():
    if not os.access(SSH_KEYGEN, os.X_OK):
        raise UpdateError(f"Updating needs {SSH_KEYGEN} to check who made the download. Install OpenSSH first")
    if not os.access(BASH, os.X_OK):
        raise UpdateError(f"Updating needs {BASH}, which this system does not have")


def unpack(archive: bytes, signature: bytes, version: str, folder: Path) -> Path:
    """Returns the new source folder. Nothing in the archive is read before its signature is checked."""
    _need_tools()
    if len(archive) > MAX_ARCHIVE or len(signature) > MAX_SIGNATURE:
        raise UpdateError("The new version is too large, so it was not installed")
    with tempfile.TemporaryDirectory() as temporary:
        signers, signed = Path(temporary, "signers"), Path(temporary, "signature")
        signers.write_text(f'{NAMESPACE} namespaces="{NAMESPACE}" {KEY}\n')
        signed.write_bytes(signature)
        if subprocess.run([SSH_KEYGEN, "-Y", "verify", "-f", signers, "-I", NAMESPACE, "-n", NAMESPACE, "-s", signed],
                          input=archive, capture_output=True).returncode:
            raise UpdateError("The download is not signed by Signifer’s maker, so it was not installed")
    top = f"signifer-{version}"
    try:
        with gzip.open(io.BytesIO(archive)) as packed:
            data = packed.read(MAX_UNPACKED + 1)
        if len(data) > MAX_UNPACKED:
            raise UpdateError("The new version is too large, so it was not installed")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            members = tar.getmembers()
            for member in members:
                parts = member.name.split("/")
                if (member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE) or member.issparse()
                        or parts[0] != top or not {"", ".", ".."}.isdisjoint(parts)):
                    raise UpdateError("The new version has a file that does not belong there, so it was not installed")
            tar.extractall(folder, members, filter="data")
    except (OSError, EOFError, ValueError, zlib.error, tarfile.TarError) as error:
        raise UpdateError(f"The new version could not be unpacked: {error}") from error
    if _version_in(folder / top) != version:
        raise UpdateError(f"The download is not version {version}, so it was not installed")
    if missing := [name for name in ESSENTIAL if not (folder / top / name).is_file()]:
        raise UpdateError(f"The new version has no {missing[0]}, so it was not installed")
    return folder / top


@contextmanager
def _alone():
    """Waits for install.sh, uninstall.sh or another update. They all lock the folder that holds APP, which stays."""
    lock = os.open(APP.parent, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield lock
    finally:
        os.close(lock)


def install(version: str, allowed: Path | None = None) -> None:
    """allowed is a file that must still exist right before installing, because the download can take long."""
    def look():
        _need_own_copy()
        old = installed()
        if not numbers(version) or numbers(version) <= numbers(old):
            raise UpdateError(f"Signifer {old} is already installed")
        return old
    look()
    _need_tools()
    url = f"{DOWNLOADS}/v{version}/{_archive(version)}"
    archive, signature = _get(url, MAX_ARCHIVE), _get(url + ".sig", MAX_SIGNATURE)
    with tempfile.TemporaryDirectory(prefix="signifer-") as work:
        source = unpack(archive, signature, version, Path(work))
        with _alone() as lock:
            old = look()
            if allowed and not (allowed.exists() and checks_daily()):
                return
            # The script keeps the lock too, in case this process is stopped before it.
            result = subprocess.run(
                [BASH, source / "packaging/install.sh"], pass_fds=[lock], stdin=subprocess.DEVNULL, capture_output=True,
                text=True, env={name: os.environ[name] for name in SESSION if name in os.environ} | {
                    "PATH": PATH, "XDG_DATA_HOME": str(APP.parent), "SIGNIFER_LOCK": str(lock)}
                | ({"SIGNIFER_ALLOWED": str(allowed)} if allowed else {}))
            if installed() != version:
                reason = (result.stderr.strip().splitlines() or ["the installer gave no reason"])[-1]
                raise UpdateError(f"The update did not work, so you still have {old}: {reason}")
    if result.returncode:
        raise UpdateError(f"Signifer {version} is installed, but its service was not restarted. Log out and in again")


def auto() -> None:
    if not checks_daily():
        return  # turned off while a failed check was waiting for another try
    version, allowed = offered(check()), state_file("install")
    if version and allowed.exists():
        install(version, allowed)


def verify(file: str) -> None:
    """For packaging/release.sh: would an installed copy accept this file and the .sig beside it?"""
    path = Path(file)
    with tempfile.TemporaryDirectory() as folder:
        unpack(path.read_bytes(), Path(file + ".sig").read_bytes(),
               path.name.removeprefix("signifer-").removesuffix(".tar.gz"), Path(folder))


def main(arguments: list[str]) -> int:
    command, *rest = arguments
    try:
        {"check": check, "install": install, "auto": auto, "verify": verify}[command](*rest)
    except UpdateError as error:
        print(error, file=sys.stderr)
        return 1
    except OSError as error:
        print(f"Signifer’s files could not be changed: {error.strerror or error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
