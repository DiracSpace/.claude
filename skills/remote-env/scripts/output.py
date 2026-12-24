"""What a result may print: ASCII JSON, small enough that the host never saves it to a file of its own."""

import json
import re
from typing import Any

# The host saves a command's output to a file when it passes about 30,000 characters, and no cleanup here would reach
# that copy. The margin leaves room for the header and for the escaping the sdlc plugin adds around it.
MAX_OUTPUT_CHARS = 24_000
MAX_ERROR_CHARS = 2_000  # an error can quote the value it failed on, however long
REDACTED = "[redacted]"
# How the name of a field that holds a secret ends, once lowercase and without punctuation.
SECRET_NAME = re.compile(
    r"(secret|password|passwd|pwd|token|apikey|accesskey|privatekey|credentials?|connectionstring|cookie"
    r"|authorization|authorizationcode)$"
)


def serialize(value: Any) -> str:
    """JSON in ASCII only: a Windows pipe encodes the output as cp1252, which most of Unicode does not fit in."""
    return json.dumps(value, default=str)


def redact(value: Any) -> Any:
    """Hides the text of every field named like a secret, at any depth. A number stays: it is a count, not a secret.
    A secret written inside a message, or renamed by the query, is not caught."""
    if isinstance(value, dict):
        return {
            name: hide(item) if SECRET_NAME.search(re.sub(r"[^a-z0-9]", "", str(name).lower())) else redact(item)
            for name, item in value.items()
        }
    return [redact(item) for item in value] if isinstance(value, list) else value


def hide(value: Any) -> Any:
    return value if value is None or isinstance(value, int | float) else REDACTED


def fit(rows: list[dict[str, Any]], budget: int = MAX_OUTPUT_CHARS) -> list[dict[str, Any]]:
    """The first rows whose printed form stays within the budget."""
    used: int = 0
    for index, row in enumerate(rows):
        used += len(serialize(row)) + 2  # the ", " between rows
        if used > budget:
            return rows[:index]
    return rows


def hint(shown: int, found: int, advice: str) -> str:
    return f"{shown} of the {found} rows read fit in {MAX_OUTPUT_CHARS:,} characters: {advice}"
