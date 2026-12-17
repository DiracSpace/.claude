"""Provision a read-only Postgres user for the remote-env skill: one per instance, reading every database on it.

The password is sent to Postgres only as a SCRAM-SHA-256 verifier computed here, so the plain password never reaches
the server, its statement log or the SSH session. The SQL is idempotent: running it again rotates the password and
re-applies the grants.
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from typing import Any

ROLE_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
DATABASE_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}$")
SCRAM_ITERATIONS = 4096
POSTGRES_PORT = 5432
MINIMUM_VERSION = 140000  # pg_read_all_data arrived in Postgres 14
DEFAULT_DATABASE = "postgres"
DEFAULT_ROLE = "claude_ro"
REDACTED = "<SCRAM verifier, redacted>"


class ProvisionError(Exception):
    pass


@dataclass(frozen=True)
class Endpoint:
    """Where the tunnel reaches the instance from the node, and why. With `container` set, the runner looks the
    address up by that name each time instead of keeping `host`."""

    host: str
    port: int
    note: str
    exposed: bool = False
    container: str | None = None

    @property
    def shown(self) -> str:
        return f"container {self.container}:{self.port}" if self.container else f"{self.host}:{self.port}"


def new_password() -> str:
    return secrets.token_urlsafe(32)


def scram_verifier(password: str, salt: bytes | None = None, iterations: int = SCRAM_ITERATIONS) -> str:
    """The SCRAM-SHA-256 verifier Postgres stores for a password (RFC 5802, RFC 7677).

    The generated passwords are ASCII, so SASLprep leaves them unchanged.
    """
    salt = salt if salt is not None else secrets.token_bytes(16)
    salted: bytes = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key: bytes = hmac.digest(salted, b"Client Key", "sha256")
    stored_key: bytes = hashlib.sha256(client_key).digest()
    server_key: bytes = hmac.digest(salted, b"Server Key", "sha256")

    def encode(raw: bytes) -> str:
        return base64.b64encode(raw).decode("ascii")

    return f"SCRAM-SHA-256${iterations}:{encode(salt)}${encode(stored_key)}:{encode(server_key)}"


def identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def validate(role: str, database: str) -> None:
    if not ROLE_PATTERN.match(role):
        raise ProvisionError(f"role {role!r} must be lowercase letters, digits and '_', starting with a letter or '_'")
    if not DATABASE_PATTERN.match(database):
        raise ProvisionError(f"database {database!r} must be letters, digits, '_', '.' or '-'")


def provisioning_sql(role: str, verifier: str) -> str:
    """A psql script, run with -1 (one transaction) and ON_ERROR_STOP, that creates or updates the read-only user.

    The user reads every table in every database on the instance, including ones created later, through the
    built-in `pg_read_all_data` role (Postgres 14 and later). It never gains write access: that role grants SELECT
    and USAGE only, and the user's own default keeps each transaction read-only.
    """
    if not ROLE_PATTERN.match(role):
        raise ProvisionError(f"role {role!r} must be lowercase letters, digits and '_', starting with a letter or '_'")
    role_id, role_literal = identifier(role), literal(role)
    return "\n".join(
        [
            f"SELECT format('CREATE ROLE %I', {role_literal})"
            f" WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = {role_literal})\\gexec",
            f"ALTER ROLE {role_id} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
            f" CONNECTION LIMIT 5 PASSWORD {literal(verifier)};",
            f"ALTER ROLE {role_id} SET default_transaction_read_only = on;",
            f"ALTER ROLE {role_id} SET statement_timeout = '30s';",
            f"GRANT pg_read_all_data TO {role_id};",
            "",
        ]
    )


def redact(sql: str, verifier: str) -> str:
    return sql.replace(verifier, REDACTED)


def choose_endpoint(ports: dict[str, Any] | None, addresses: list[str], container: str) -> Endpoint:
    """How the node reaches the instance, from `docker inspect`'s port bindings and network addresses.

    A port published on the node's loopback wins. A port published on every interface works too, but Docker-published
    ports bypass the firewall, so it is flagged. Without a published port, the target keeps the container's name and
    the runner looks up its address each time, because the address changes whenever the container is recreated.
    """
    bindings: list[dict[str, str]] = (ports or {}).get(f"{POSTGRES_PORT}/tcp") or []
    for binding in bindings:
        if binding.get("HostIp") in ("127.0.0.1", "::1"):
            return Endpoint("127.0.0.1", int(binding["HostPort"]), "published on the node's loopback")
    for binding in bindings:
        if binding.get("HostIp") in ("", "0.0.0.0", "::"):
            return Endpoint(
                "127.0.0.1",
                int(binding["HostPort"]),
                "published on every interface: reachable from the internet, publish it on 127.0.0.1 instead",
                exposed=True,
            )
    usable: list[str] = [address for address in addresses if address]
    if not usable:
        raise ProvisionError("the container has no published port and no network address the node can reach")
    return Endpoint(
        usable[0], POSTGRES_PORT, f"by container name, now at {usable[0]}; looked up on each query", container=container
    )


def target_entry(endpoint: Endpoint, database: str, role: str) -> dict[str, Any]:
    reached: dict[str, Any] = {"container": endpoint.container} if endpoint.container else {"host": endpoint.host}
    return {"kind": "postgres"} | reached | {"port": endpoint.port, "database": database, "user": role}


def add_target(descriptor: dict[str, Any], environment: str, target: str, entry: dict[str, Any]) -> dict[str, Any]:
    """The descriptor with the target added. Re-adding the same entry is a no-op; a different one is refused."""
    environments: dict[str, Any] = descriptor.get("environments") or {}
    if environment not in environments:
        raise ProvisionError(f"the descriptor has no environment {environment!r}")
    targets: dict[str, Any] = environments[environment].setdefault("targets", {})
    existing: Any = targets.get(target)
    if existing is not None and existing != entry:
        raise ProvisionError(
            f"target {target!r} already exists with other values ({json.dumps(existing)}); choose another name"
        )
    targets[target] = entry
    return descriptor
