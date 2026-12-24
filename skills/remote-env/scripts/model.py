"""What every kind of target shares: the environments and targets of a descriptor, the errors and the masking."""

from dataclasses import dataclass, field
from typing import Any

TIERS = ("local", "nonprod", "production")
MAX_ROWS = 500


class UsageError(Exception):
    pass


class RefusedError(Exception):
    pass


class QueryError(Exception):
    pass


@dataclass(frozen=True)
class Target:
    """A database reached through a node. A `container` target has no fixed host: its address is looked up on the
    node each time, because the platform gives a container a new address whenever it recreates it."""

    name: str
    kind: str
    host: str
    port: int
    database: str
    user: str
    container: str | None = None


@dataclass(frozen=True)
class LogTarget:
    """Log streams reached over HTTPS with a read-only API key, with no node in between."""

    name: str
    kind: str
    url: str
    streams: tuple[str, ...]


@dataclass(frozen=True)
class Environment:
    world: str
    name: str
    tier: str
    node: str | None
    ssh_user: str | None
    targets: dict[str, Target | LogTarget] = field(default_factory=dict)


def mask(text: str, secret: str) -> str:
    return text.replace(secret, "***") if len(secret) >= 4 else text


def mask_values(value: Any, secret: str) -> Any:
    """Masks the secret inside every string of a result, before it is serialized and escaped."""
    if isinstance(value, str):
        return mask(value, secret)
    if isinstance(value, dict):
        return {mask(str(key), secret): mask_values(item, secret) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [mask_values(item, secret) for item in value]
    return mask(str(value), secret) if not isinstance(value, int | float | bool | type(None)) else value
