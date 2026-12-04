# /// script
# requires-python = ">=3.14"
# dependencies = ["httpx>=0.28.1"]
#
# [tool.uv]
# exclude-newer = "7 days"
# ///
"""Keeps the GBM+ session: where it is stored, whether it still works, and how to renew it.

Commands (no network unless noted):

    gbm_session.py status     prints JSON: state, minutes_left, store, secret_tool, email_source
    gbm_session.py refresh    renews the access token from the refresh token (one request to auth.gbm.com)

The session holds the tokens, their times and the device's coordinates, and nothing else: no password, no code, no
email. It is stored by the first store that works (see `gbm-api.md`, "Session storage"): Windows DPAPI, the Linux Secret
Service through `secret-tool`, or a `0600` file the user agreed to. No token is ever printed.

`status` states: `valid`, `expired` (renewable or not) and `missing`. An access token older than 10 minutes counts as
expired, because GBM ends tokens earlier than the lifetime it states.

Exit codes: 0 done, 2 a wrong argument or a setting to fix, 3 GBM refused the renewal, 5 the service failed.
"""

import argparse
import ctypes
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gbm_http  # noqa: E402
from gbm_http import CLIENT_ID, GbmError, Secret, SessionMissingError, SessionRefusedError, UsageError  # noqa: E402

logger: logging.Logger = logging.getLogger(__name__)

ACCESS_TRUST = timedelta(minutes=10)
SERVICE_NAME = "finance"
ACCOUNT_NAME = "gbm"
PROBE_ACCOUNT = "finance-probe-never-stored"
INSTALL_COMMANDS: dict[str, str] = {
    "debian": "sudo apt install libsecret-tools",
    "fedora": "sudo dnf install libsecret",
    "arch": "sudo pacman -S libsecret",
}


def store_dir() -> Path:
    return Path.home() / ".finance"


def credentials_dir() -> Path:
    return store_dir() / ".credentials"


@dataclass(frozen=True)
class Session:
    """The tokens GBM issued, when they were issued, and the device's place the requests carry."""

    access_token: Secret
    refresh_token: Secret | None
    obtained_at: datetime
    expires_in: int
    latitude: float
    longitude: float
    client_id: str = CLIENT_ID

    def age(self, now: datetime) -> timedelta:
        return now - self.obtained_at

    def state(self, now: datetime) -> str:
        return "valid" if self.age(now) < ACCESS_TRUST else "expired"

    def minutes_left(self, now: datetime) -> int:
        return max(0, int((ACCESS_TRUST - self.age(now)).total_seconds() // 60))

    def to_json(self) -> str:
        return json.dumps(
            {
                "access_token": self.access_token.reveal(),
                "refresh_token": self.refresh_token.reveal() if self.refresh_token else None,
                "obtained_at": self.obtained_at.isoformat(),
                "expires_in": self.expires_in,
                "latitude": self.latitude,
                "longitude": self.longitude,
                "client_id": self.client_id,
            }
        )

    @classmethod
    def from_json(cls, text: str) -> Session:
        try:
            raw: dict[str, Any] = json.loads(text)
            refresh: str | None = raw.get("refresh_token")
            return cls(
                access_token=Secret(str(raw["access_token"])),
                refresh_token=Secret(refresh) if refresh else None,
                obtained_at=datetime.fromisoformat(raw["obtained_at"]),
                expires_in=int(raw.get("expires_in", 3600)),
                latitude=float(raw["latitude"]),
                longitude=float(raw["longitude"]),
                client_id=str(raw.get("client_id", CLIENT_ID)),
            )
        except (ValueError, KeyError, TypeError) as error:
            raise UsageError("the saved session is damaged; run the login again") from error

    @classmethod
    def from_tokens(cls, tokens: Mapping[str, Any], *, latitude: float, longitude: float, now: datetime) -> Session:
        """Builds a session from an answer of the login, the code or the renewal."""
        access: Any = tokens.get("accessToken")
        if not isinstance(access, str) or not access:
            raise gbm_http.ServiceError("the sign-in answer holds no access token")
        refresh: Any = tokens.get("refreshToken")
        return cls(
            access_token=Secret(access),
            refresh_token=Secret(refresh) if isinstance(refresh, str) and refresh else None,
            obtained_at=now,
            expires_in=int(tokens.get("expiresIn", 3600)),
            latitude=latitude,
            longitude=longitude,
        )


class Vault(Protocol):
    name: str

    def load(self) -> Session | None: ...

    def save(self, session: Session) -> None: ...


class FileVault:
    """A file readable only by the user. Not encrypted: the login asks the user to type `yes` before it is used."""

    name = "file"

    def __init__(self, path: Path) -> None:
        self.path: Path = path

    def load(self) -> Session | None:
        if not self.path.exists():
            return None
        return Session.from_json(self.path.read_text(encoding="utf-8"))

    def save(self, session: Session) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary: Path = self.path.with_name(f".{self.path.name}.tmp")
        descriptor: int = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(session.to_json())
        os.replace(temporary, self.path)


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(function: str, data: bytes) -> bytes:
    """Windows DPAPI through ctypes: only this Windows account can decrypt what it encrypted."""
    windll: Any = getattr(ctypes, "windll", None)
    if windll is None:
        raise UsageError("Windows DPAPI is not available on this system")
    source = _DataBlob(
        len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char))
    )
    result = _DataBlob()
    ui_forbidden: int = 0x1
    if function == "protect":
        ok: int = windll.crypt32.CryptProtectData(
            ctypes.byref(source), "finance GBM session", None, None, None, ui_forbidden, ctypes.byref(result)
        )
    else:
        ok = windll.crypt32.CryptUnprotectData(
            ctypes.byref(source), None, None, None, None, ui_forbidden, ctypes.byref(result)
        )
    if not ok:
        raise UsageError(f"Windows could not {function} the session; run the login again")
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        windll.kernel32.LocalFree(result.pbData)


class DpapiVault:
    name = "dpapi"

    def __init__(self, path: Path) -> None:
        self.path: Path = path

    def load(self) -> Session | None:
        if not self.path.exists():
            return None
        return Session.from_json(_dpapi("unprotect", self.path.read_bytes()).decode("utf-8"))

    def save(self, session: Session) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path = self.path.with_name(f".{self.path.name}.tmp")
        temporary.write_bytes(_dpapi("protect", session.to_json().encode("utf-8")))
        os.replace(temporary, self.path)


Runner = Callable[..., subprocess.CompletedProcess[str]]


class SecretServiceVault:
    """The Linux Secret Service through `secret-tool`, which takes the secret on stdin, never in the arguments."""

    name = "secret_service"

    def __init__(self, runner: Runner = subprocess.run) -> None:
        self._runner: Runner = runner

    def load(self) -> Session | None:
        done = self._runner(
            ["secret-tool", "lookup", "service", SERVICE_NAME, "account", ACCOUNT_NAME],
            capture_output=True,
            text=True,
            check=False,
        )
        return Session.from_json(done.stdout) if done.returncode == 0 and done.stdout.strip() else None

    def save(self, session: Session) -> None:
        done = self._runner(
            ["secret-tool", "store", "--label=finance GBM session", "service", SERVICE_NAME, "account", ACCOUNT_NAME],
            input=session.to_json(),
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode != 0:
            raise UsageError("the keyring refused to store the session")


@dataclass(frozen=True)
class VaultChoice:
    """The store in use (or None when the user must act), and what the check of `secret-tool` found."""

    vault: Vault | None
    secret_tool: str


def probe_secret_tool(which: Callable[[str], str | None], runner: Runner) -> str:
    """`ready`, `missing` (not installed) or `no_service` (installed, but no keyring answers)."""
    if which("secret-tool") is None:
        return "missing"
    done = runner(
        ["secret-tool", "lookup", "service", SERVICE_NAME, "account", PROBE_ACCOUNT],
        capture_output=True,
        text=True,
        check=False,
    )
    return "ready" if done.returncode == 1 and not done.stderr.strip() else "no_service"


def open_vault(
    *,
    allow_file: bool = False,
    system: str | None = None,
    which: Callable[[str], str | None] = shutil.which,
    runner: Runner = subprocess.run,
    directory: Path | None = None,
) -> VaultChoice:
    """Picks the store. On Linux a missing keyring gives no vault, unless a file exists or `allow_file` is set."""
    folder: Path = directory or credentials_dir()
    kind: str = system or platform.system()
    file_vault = FileVault(folder / "gbm-session.json")
    if kind == "Windows":
        return VaultChoice(DpapiVault(folder / "gbm-session.bin"), "not_applicable")
    if kind != "Linux":
        return VaultChoice(file_vault, "not_applicable")
    tool: str = probe_secret_tool(which, runner)
    if tool == "ready":
        return VaultChoice(SecretServiceVault(runner), tool)
    if allow_file or file_vault.path.exists():
        return VaultChoice(file_vault, tool)
    return VaultChoice(None, tool)


def install_command(os_release: str | None = None) -> str:
    """The command that installs `secret-tool` for this Linux system, from `/etc/os-release`. Printed, never run."""
    text: str = os_release if os_release is not None else _read_os_release()
    fields: dict[str, str] = {}
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            fields[key] = value.strip().strip('"')
    families: list[str] = [fields.get("ID", ""), *fields.get("ID_LIKE", "").split()]
    for family in families:
        if family in ("debian", "ubuntu"):
            return INSTALL_COMMANDS["debian"]
        if family in ("fedora", "rhel"):
            return INSTALL_COMMANDS["fedora"]
        if family == "arch":
            return INSTALL_COMMANDS["arch"]
    return "install the package that provides `secret-tool` (libsecret) with your package manager"


def _read_os_release() -> str:
    try:
        return Path("/etc/os-release").read_text(encoding="utf-8")
    except OSError:
        return ""


@dataclass(frozen=True)
class Config:
    """The email and the device's place, from the environment first and `~/.finance/.env` second."""

    email: Secret | None
    latitude: float | None
    longitude: float | None
    email_source: str


def parse_env_file(text: str) -> dict[str, str]:
    """`KEY=value` lines. A `#` starts a comment, and a value may be in single or double quotes."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line: str = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip().removeprefix("export ").strip()] = value
    return values


def _coordinate(name: str, raw: str | None, limit: float) -> float | None:
    if raw is None or not raw.strip():
        return None
    try:
        value: float = float(raw)
    except ValueError as error:
        raise UsageError(f"{name} must be a number, got '{raw}'.") from error
    if not -limit <= value <= limit:
        raise UsageError(f"{name} must be between {-limit:g} and {limit:g}, got {value:g}.")
    return value


def load_config(environ: Mapping[str, str], env_file: Path | None = None) -> Config:
    """A variable already in the environment wins over the file, so a stray `.env` cannot redirect a run."""
    path: Path = env_file if env_file is not None else store_dir() / ".env"
    from_file: dict[str, str] = {}
    try:
        from_file = parse_env_file(path.read_text(encoding="utf-8"))
    except OSError:
        pass

    def pick(name: str) -> tuple[str | None, str]:
        if environ.get(name, "").strip():
            return environ[name], "environment"
        if from_file.get(name, "").strip():
            return from_file[name], "file"
        return None, "prompt"

    email, source = pick("GBM_EMAIL")
    latitude, _ = pick("GBM_DEVICE_LATITUDE")
    longitude, _ = pick("GBM_DEVICE_LONGITUDE")
    return Config(
        email=Secret(email.strip()) if email else None,
        latitude=_coordinate("GBM_DEVICE_LATITUDE", latitude, 90),
        longitude=_coordinate("GBM_DEVICE_LONGITUDE", longitude, 180),
        email_source=source,
    )


def require_session(choice: VaultChoice) -> Session:
    """The saved session, or the error that says what the user does next."""
    if choice.vault is None:
        raise SessionMissingError(f"no place to keep a session yet (secret-tool: {choice.secret_tool}); run the login")
    session: Session | None = choice.vault.load()
    if session is None:
        raise SessionMissingError("no saved session; run the login")
    return session


def refresh_session(session: Session, *, transport: httpx.BaseTransport | None = None, now: datetime) -> Session:
    """Renews through auth.gbm.com. The new refresh token replaces the old one when the service sends one."""
    if session.refresh_token is None:
        raise SessionRefusedError("the session has no refresh token; run the login")
    answer: dict[str, Any] = gbm_http.post_auth(
        gbm_http.REFRESH_URL,
        {"ClientId": session.client_id, "RefreshToken": session.refresh_token.reveal()},
        latitude=session.latitude,
        longitude=session.longitude,
        transport=transport,
        known=(session.refresh_token.reveal(),),
    )
    renewed: Session = Session.from_tokens(answer, latitude=session.latitude, longitude=session.longitude, now=now)
    if renewed.refresh_token is None:
        renewed = Session(
            access_token=renewed.access_token,
            refresh_token=session.refresh_token,
            obtained_at=renewed.obtained_at,
            expires_in=renewed.expires_in,
            latitude=renewed.latitude,
            longitude=renewed.longitude,
            client_id=renewed.client_id,
        )
    return renewed


def fresh_session(
    choice: VaultChoice, *, transport: httpx.BaseTransport | None = None, now: datetime | None = None
) -> Session:
    """The saved session, renewed first when its access token is old. For the scripts that read the account."""
    moment: datetime = now or datetime.now(UTC)
    session: Session = require_session(choice)
    if session.state(moment) == "valid":
        return session
    renewed: Session = refresh_session(session, transport=transport, now=moment)
    if choice.vault is not None:
        choice.vault.save(renewed)
    return renewed


def status(choice: VaultChoice, config: Config, now: datetime) -> dict[str, Any]:
    result: dict[str, Any] = {
        "state": "missing",
        "minutes_left": 0,
        "refreshable": False,
        "store": choice.vault.name if choice.vault else "none",
        "secret_tool": choice.secret_tool,
        "email_source": config.email_source,
    }
    if choice.vault is None:
        return result
    session: Session | None = choice.vault.load()
    if session is not None:
        result.update(
            state=session.state(now),
            minutes_left=session.minutes_left(now),
            refreshable=session.refresh_token is not None,
        )
    return result


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("status", "refresh"))
    return parser.parse_args(argv)


def main(
    argv: list[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    choice: VaultChoice | None = None,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
    env_file: Path | None = None,
) -> int:
    args: argparse.Namespace = parse_args(argv)
    moment: datetime = now or datetime.now(UTC)
    try:
        config: Config = load_config(environ if environ is not None else os.environ, env_file)
        picked: VaultChoice = choice or open_vault()
        if args.command == "status":
            print(json.dumps(status(picked, config, moment), indent=2))
            return gbm_http.EXIT_OK
        session: Session = require_session(picked)
        renewed: Session = refresh_session(session, transport=transport, now=moment)
        assert picked.vault is not None
        picked.vault.save(renewed)
        print(json.dumps({"state": renewed.state(moment), "minutes_left": renewed.minutes_left(moment)}, indent=2))
        return gbm_http.EXIT_OK
    except GbmError as error:
        print(f"error: {gbm_http.redact(str(error))}", file=sys.stderr)
        return error.exit_code


if __name__ == "__main__":
    sys.exit(main())
