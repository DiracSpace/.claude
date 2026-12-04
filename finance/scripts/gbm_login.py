# /// script
# requires-python = ">=3.14"
# dependencies = ["httpx>=0.28.1"]
#
# [tool.uv]
# exclude-newer = "7 days"
# ///
"""Interactive GBM+ login. Run it in your own terminal, never through an assistant: it asks for secrets.

    uv run --script gbm_login.py

It checks where the session can be kept before it asks for anything. On Linux with no `secret-tool`, it prints the
install command for the system and stops. It then asks for what is missing: the account email and the device's
approximate latitude and longitude (unless `GBM_EMAIL`, `GBM_DEVICE_LATITUDE` and `GBM_DEVICE_LONGITUDE` are set in the
environment or in `~/.finance/.env`), then the password and the six-digit code from the authenticator app, which are
typed and never read from the environment or a file. Nothing but the tokens and the coordinates is saved.

A refused login is never retried: a second try can lock the account.

Exit codes: 0 saved, 2 something to fix first (a missing tool, a setting, a wrong answer), 3 GBM refused,
5 the service failed.
"""

import getpass
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gbm_http  # noqa: E402
import gbm_session  # noqa: E402
from gbm_http import CLIENT_ID, GbmError, Secret, ServiceError, UsageError  # noqa: E402
from gbm_session import Config, Session, VaultChoice  # noqa: E402

CHALLENGE_TYPE = "SOFTWARE_TOKEN_MFA"


@dataclass(frozen=True)
class Prompts:
    """Where the answers come from. Tests pass fixed ones; the real run asks the terminal."""

    ask: Callable[[str], str] = input
    ask_secret: Callable[[str], str] = getpass.getpass
    say: Callable[[str], None] = print


def choose_vault(choice: VaultChoice, prompts: Prompts, system: str, os_release: str | None = None) -> VaultChoice:
    """Stops before any secret is typed when the session has no place to live. The plain file needs a typed `yes`."""
    if choice.vault is not None:
        return choice
    if choice.secret_tool == "missing":
        command: str = gbm_session.install_command(os_release)
        prompts.say(
            "The system keyring tool `secret-tool` is not installed, so the session cannot be kept safely.\n"
            f"Install it, then run the login again:\n\n    {command}\n"
        )
        raise UsageError("secret-tool is missing")
    prompts.say(
        "No system keyring is available here (a server, WSL, or a system without DPAPI or the Secret Service).\n"
        "The session can be kept in a file readable only by you. That file is NOT encrypted."
    )
    if prompts.ask("Type yes to keep it in that file: ").strip().lower() != "yes":
        raise UsageError("no place to keep the session, so nothing was asked or saved")
    return gbm_session.open_vault(allow_file=True, system=system)


def _coordinate(config_value: float | None, label: str, limit: float, prompts: Prompts) -> float:
    if config_value is not None:
        return config_value
    raw: str = prompts.ask(f"Approximate {label} of this device (a number): ").strip()
    try:
        value: float = float(raw)
    except ValueError as error:
        raise UsageError(f"{label} must be a number") from error
    if not -limit <= value <= limit:
        raise UsageError(f"{label} must be between {-limit:g} and {limit:g}")
    return value


def run_login(
    config: Config,
    choice: VaultChoice,
    prompts: Prompts,
    *,
    transport: httpx.BaseTransport | None = None,
    now: datetime | None = None,
) -> Session:
    """Logs in, answers the code, and saves the session. Returns it; nothing it holds is printed."""
    assert choice.vault is not None
    email: Secret = config.email or Secret(prompts.ask("GBM+ account email: ").strip())
    latitude: float = _coordinate(config.latitude, "latitude", 90, prompts)
    longitude: float = _coordinate(config.longitude, "longitude", 180, prompts)
    if not email:
        raise UsageError("an email is required")
    password: Secret = Secret(prompts.ask_secret("Password (not shown): "))
    if not password:
        raise UsageError("a password is required")
    known: tuple[str, ...] = (email.reveal(), password.reveal())

    first: dict[str, Any] = gbm_http.post_auth(
        gbm_http.LOGIN_URL,
        {"clientid": CLIENT_ID, "user": email.reveal(), "password": password.reveal()},
        latitude=latitude,
        longitude=longitude,
        transport=transport,
        known=known,
    )
    tokens: dict[str, Any] = first
    if "accessToken" not in first:
        info: Any = first.get("challengeInfo")
        if not isinstance(info, dict) or info.get("challengeType") != CHALLENGE_TYPE:
            raise ServiceError("GBM asked for a step this script does not handle")
        code: str = prompts.ask_secret("Six-digit code from your authenticator app (not shown): ").strip()
        if not (code.isdigit() and len(code) == 6):
            raise UsageError("the code is six digits")
        tokens = gbm_http.post_auth(
            gbm_http.CHALLENGE_URL,
            {
                "clientid": CLIENT_ID,
                "user": info.get("user"),
                "session": info.get("session"),
                "code": code,
                "challengeType": CHALLENGE_TYPE,
            },
            latitude=latitude,
            longitude=longitude,
            transport=transport,
            known=(*known, str(info.get("session", "")), code),
        )
    session: Session = Session.from_tokens(tokens, latitude=latitude, longitude=longitude, now=now or datetime.now(UTC))
    choice.vault.save(session)
    return session


def main(
    *,
    environ: Mapping[str, str] | None = None,
    prompts: Prompts | None = None,
    choice: VaultChoice | None = None,
    transport: httpx.BaseTransport | None = None,
    system: str | None = None,
    env_file: Path | None = None,
) -> int:
    asker: Prompts = prompts or Prompts()
    kind: str = system or gbm_session.platform.system()
    try:
        config: Config = gbm_session.load_config(environ if environ is not None else os.environ, env_file)
        picked: VaultChoice = choose_vault(choice or gbm_session.open_vault(system=kind), asker, kind)
        session: Session = run_login(config, picked, asker, transport=transport)
        assert picked.vault is not None
        asker.say(
            f"Saved (store: {picked.vault.name}). Valid for about {session.minutes_left(datetime.now(UTC))} minutes."
        )
        return gbm_http.EXIT_OK
    except GbmError as error:
        asker.say(f"error: {gbm_http.redact(str(error))}")
        return error.exit_code


if __name__ == "__main__":
    sys.exit(main())
