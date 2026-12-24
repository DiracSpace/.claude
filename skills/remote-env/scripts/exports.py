"""Log exports: files under `<root>/dumps/remote-env/`, beside the worlds, deleted once the issue is resolved.

They have a folder of their own so that deleting an export can never reach a dump the user saved there. Log rows can
hold personal data, so only the user's own account can read the folder and its files.
"""

import datetime as dt
import json
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from model import UsageError

FOLDER = Path("dumps") / "remote-env"
SUFFIX = ".jsonl"


def write(root: Path, reference: str, rows: Iterable[dict[str, Any]], now: dt.datetime) -> Path:
    folder: Path = root / FOLDER
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)  # also when it was already there
    path: Path = folder / f"{reference.replace('/', '-')}-{now.astimezone(dt.UTC):%Y%m%dT%H%M%S%fZ}{SUFFIX}"
    descriptor: int = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with open(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.writelines(json.dumps(row, default=str, ensure_ascii=False) + "\n" for row in rows)
    return path


def listed(root: Path) -> list[Path]:
    return sorted((root / FOLDER).glob(f"*{SUFFIX}"))


def describe(path: Path, now: dt.datetime) -> str:
    details: os.stat_result = path.stat()
    days: int = (now - dt.datetime.fromtimestamp(details.st_mtime, dt.UTC)).days
    return f"{path.name}  {details.st_size:,} bytes, {days} days old"


def delete(root: Path, name: str) -> Path:
    """Deletes one export, named as `exports list` prints it. A path is refused: only the export folder is in reach."""
    path: Path | None = next((path for path in listed(root) if path.name == name), None)
    if path is None:
        raise UsageError(f"no export named {name!r} in {root / FOLDER}; run `exports list`")
    path.unlink()
    return path
