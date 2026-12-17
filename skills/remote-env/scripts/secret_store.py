"""Keep each remote target's password in the operating system's own secret store.

Windows: a file per secret, encrypted with DPAPI for the current Windows account.
Linux: the Secret Service (GNOME Keyring, KWallet) through `secret-tool`, which takes the secret on stdin.
Anything else has no store, and the caller says so. There is no plaintext fallback.

A secret never appears in a command line, a log or the output: only whether it is set.
"""

import ctypes
import hashlib
import os
import platform
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

SERVICE_NAME = "claude-remote-env"
PROBE_ACCOUNT = "__probe__"
INSTALL_COMMANDS = {
    "debian": "sudo apt install libsecret-tools",
    "fedora": "sudo dnf install libsecret",
    "arch": "sudo pacman -S libsecret",
}

Runner = Callable[..., subprocess.CompletedProcess[str]]


class StoreError(Exception):
    pass


class Store(Protocol):
    name: str

    def get(self, account: str) -> str | None: ...

    def put(self, account: str, secret: str) -> None: ...

    def delete(self, account: str) -> bool: ...


def credentials_dir() -> Path:
    return Path.home() / ".remote-env" / "credentials"


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(function: str, data: bytes) -> bytes:
    """Windows DPAPI through ctypes: only this Windows account can decrypt what it encrypted."""
    windll: Any = getattr(ctypes, "windll", None)
    if windll is None:
        raise StoreError("Windows DPAPI is not available on this system")
    source = _DataBlob(
        len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char))
    )
    result = _DataBlob()
    ui_forbidden: int = 0x1
    if function == "protect":
        ok: int = windll.crypt32.CryptProtectData(
            ctypes.byref(source), SERVICE_NAME, None, None, None, ui_forbidden, ctypes.byref(result)
        )
    else:
        ok = windll.crypt32.CryptUnprotectData(
            ctypes.byref(source), None, None, None, None, ui_forbidden, ctypes.byref(result)
        )
    if not ok:
        raise StoreError(f"Windows could not {function} the secret")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        windll.kernel32.LocalFree(result.pbData)


class DpapiStore:
    name = "dpapi"

    def __init__(self, folder: Path, codec: Callable[[str, bytes], bytes] = _dpapi) -> None:
        self.folder: Path = folder
        self._codec = codec

    def _path(self, account: str) -> Path:
        # The account holds `/`; a digest gives a safe, stable file name.
        return self.folder / f"{hashlib.sha256(account.encode('utf-8')).hexdigest()[:32]}.bin"

    def get(self, account: str) -> str | None:
        path: Path = self._path(account)
        if not path.exists():
            return None
        return self._codec("unprotect", path.read_bytes()).decode("utf-8")

    def put(self, account: str, secret: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        path: Path = self._path(account)
        temporary: Path = path.with_name(f".{path.name}.tmp")
        temporary.write_bytes(self._codec("protect", secret.encode("utf-8")))
        os.replace(temporary, path)

    def delete(self, account: str) -> bool:
        path: Path = self._path(account)
        if not path.exists():
            return False
        path.unlink()
        return True


class SecretServiceStore:
    """The Linux Secret Service through `secret-tool`. The secret goes on stdin, never in the arguments."""

    name = "secret_service"

    def __init__(self, runner: Runner = subprocess.run) -> None:
        self._runner: Runner = runner

    def get(self, account: str) -> str | None:
        done = self._runner(
            ["secret-tool", "lookup", "service", SERVICE_NAME, "account", account],
            capture_output=True,
            text=True,
            check=False,
        )
        return done.stdout if done.returncode == 0 and done.stdout else None

    def put(self, account: str, secret: str) -> None:
        done = self._runner(
            ["secret-tool", "store", f"--label={SERVICE_NAME} {account}", "service", SERVICE_NAME, "account", account],
            input=secret,
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode != 0:
            raise StoreError("the keyring refused to store the secret")

    def delete(self, account: str) -> bool:
        if self.get(account) is None:
            return False
        done = self._runner(
            ["secret-tool", "clear", "service", SERVICE_NAME, "account", account],
            capture_output=True,
            text=True,
            check=False,
        )
        return done.returncode == 0


def probe_secret_tool(which: Callable[[str], str | None] = shutil.which, runner: Runner = subprocess.run) -> str:
    """`ready`, `missing` (not installed) or `no_service` (installed, but no keyring answers)."""
    if which("secret-tool") is None:
        return "missing"
    done = runner(
        ["secret-tool", "lookup", "service", SERVICE_NAME, "account", PROBE_ACCOUNT],
        capture_output=True,
        text=True,
        check=False,
    )
    # A working keyring answers a lookup of a missing item with exit 1 and nothing on stderr.
    return "ready" if done.returncode in (0, 1) and not done.stderr.strip() else "no_service"


def open_store(
    *,
    system: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
    runner: Runner = subprocess.run,
    folder: Path | None = None,
) -> tuple[Store | None, str]:
    """The store for this system, or None, with a one-line reason the caller can show."""
    kind: str = system or platform.system()
    if kind == "Windows":
        return DpapiStore(folder or credentials_dir()), "Windows DPAPI"
    if kind != "Linux":
        return None, f"no supported secret store on {kind}"
    state: str = probe_secret_tool(which, runner)
    if state == "ready":
        return SecretServiceStore(runner), "Linux Secret Service (secret-tool)"
    if state == "missing":
        return None, f"secret-tool is not installed; install it with: {install_command()}"
    return None, "secret-tool is installed but no keyring service answers (start GNOME Keyring or KWallet)"


def install_command(os_release: str | None = None) -> str:
    """The command that installs `secret-tool` for this Linux system, from `/etc/os-release`. Printed, never run."""
    if os_release is None:
        try:
            os_release = Path("/etc/os-release").read_text(encoding="utf-8")
        except OSError:
            os_release = ""
    fields: dict[str, str] = {}
    for line in os_release.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            fields[key] = value.strip().strip('"')
    for family in [fields.get("ID", ""), *fields.get("ID_LIKE", "").split()]:
        if family in ("debian", "ubuntu"):
            return INSTALL_COMMANDS["debian"]
        if family in ("fedora", "rhel"):
            return INSTALL_COMMANDS["fedora"]
        if family == "arch":
            return INSTALL_COMMANDS["arch"]
    return "the package that provides `secret-tool` (libsecret)"
