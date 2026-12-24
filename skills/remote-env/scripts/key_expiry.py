"""When each API key stored on this machine expires.

Kept beside the machine's other remote-env state, not in the Vault: the Vault is shared between machines and the key is
not, so one machine's date would vouch for another machine's key.
"""

import datetime as dt
import json
import os
from pathlib import Path

from model import UsageError

FILE = Path(".remote-env") / "key-expiry.json"


def read(reference: str) -> dt.date | None:
    recorded: str | None = load().get(reference)
    try:
        return dt.date.fromisoformat(recorded) if recorded else None
    except (TypeError, ValueError) as error:
        raise UsageError(f"{location()} has a bad date for {reference}; run `secret set {reference}` again") from error


def record(reference: str, expires: dt.date | None) -> None:
    """Replaces the date kept for the reference; None removes it."""
    current: dict[str, str] = load()
    dates: dict[str, str] = {name: date for name, date in current.items() if name != reference}
    if expires is not None:
        dates[reference] = expires.isoformat()
    if dates == current:
        return
    path: Path = location()
    path.parent.mkdir(exist_ok=True)
    temporary: Path = path.with_name(f"{path.name}.tmp")
    temporary.write_text(json.dumps(dates, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def load() -> dict[str, str]:
    try:
        dates: object = json.loads(location().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as error:
        raise UsageError(f"{location()} is not valid JSON: {error}") from error
    if not isinstance(dates, dict):
        raise UsageError(f"{location()} must hold a JSON object")
    return dates


def location() -> Path:
    return Path.home() / FILE
