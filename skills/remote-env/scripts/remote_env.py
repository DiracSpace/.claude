# /// script
# requires-python = ">=3.14"
# dependencies = ["psycopg[binary]>=3.2,<4"]
#
# [tool.uv]
# exclude-newer = "7 days"
# ///
"""Reach a world's remote environments over Tailscale and query their databases without seeing a credential.

    list [--world W]                                   environments, tiers, nodes and whether each secret is set
    check [--world W]                                  validate the descriptors, Tailscale and the secret store
    secret set|status|delete <world>/<env>/<target>    keep a target's password in the OS secret store
    query [--approved] [--write] [--database D] <world>/<env>/<target> --sql "..."
                                                       run SQL through a Tailscale SSH tunnel, print rows as JSON
    inspect [--approved] <world>/<env>|local --probe NAME [--arg V]
                                                       run one shipped read-only host probe, print its output as JSON
    push [--approved] <world>/<env> --file F --dest CVE/NAME.sh
                                                       copy a reviewed patch script to the host (scp over Tailscale SSH)
    run-script [--approved] <world>/<env> --file F --dest CVE/NAME.sh
                                                       run that script with `sudo -n` after checking its hash and review

Descriptors are private: `<root>/Personal-Vault/<World>/environments.json`, one per world, never holding a secret.
Passwords live in Windows DPAPI or the Linux Secret Service (`secret_store.py`). `secret set` reads the password
with a hidden prompt, so only the user can type it.

Tiers:
    local       this machine; read-only unless --write
    nonprod     read-only unless --write; with --write, DDL and destructive statements are refused
    production  refused without --approved; always a read-only session, so the database rejects every write

Hosts: `inspect` runs only the probes in `security/scripts/probe.sh`, each a fixed command with a validated argument, so
there is no free-form shell. `push` and `run-script` are the only host writes; on production they need --approved and a
`<script>.review.md` whose sha256 matches the script and whose verdict is not Blocked.

Exit codes: 0 done, 1 a check found problems, a query failed or a script exited non-zero, 2 bad input,
4 refused by the tier.
"""

import argparse
import getpass
import hashlib
import importlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import secret_store

ROOT_VARIABLE = "CLAUDE_WORKSPACE_ROOT"
VAULT_FOLDERS = {"edwire": "EdWire", "constelutions": "Constelutions"}
DESCRIPTOR_NAME = "environments.json"
TIERS = ("local", "nonprod", "production")
KINDS = ("postgres",)
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
MAX_ROWS = 500
STATEMENT_TIMEOUT_MS = 30_000
TUNNEL_TIMEOUT_SECONDS = 20.0
# Statements a nonprod --write may never run: schema changes, permission changes, mass removal, and anything that
# runs code the statement text does not show (a DO block's body, a procedure, a prepared statement).
FORBIDDEN_WRITE_WORDS = re.compile(
    r"\b(delete|truncate|drop|alter|create|grant|revoke|copy|merge|vacuum|reindex|cluster|comment|security"
    r"|do(?!\s+(?:nothing|update)\b)|call|execute|prepare|lock|refresh|reassign|import)\b",
    re.IGNORECASE,
)
SIGN_IN_URL = re.compile(r"https://login\.tailscale\.com/\S+")
CONTAINER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
# Runs on the node: plain docker when the SSH user may use it, else passwordless sudo, else nothing.
DOCKER_PROBE = (
    "if docker info >/dev/null 2>&1; then echo docker;"
    " elif sudo -n docker info >/dev/null 2>&1; then echo 'sudo -n docker';"
    " else echo none; fi"
)
REMOTE_TIMEOUT_SECONDS = 60
DATABASE_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}$")
HOST_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:_-]*$")

PROBE_SCRIPT = Path(__file__).resolve().parents[3] / "security" / "scripts" / "probe.sh"
# probe name -> whether it takes an argument. The shell script has one branch per name.
PROBES: dict[str, bool] = {
    "os": False,
    "kernel": False,
    "package": True,
    "module": True,
    "sysctl": True,
    "listeners": False,
    "firewall": False,
    "service": True,
    "docker-ports": False,
    "reboot-required": False,
    "updates": False,
    "tailscale": False,
}
PROBE_ARGUMENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:@+/-]{0,127}$")
SCRIPT_DESTINATION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}/[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.sh$")
REVIEW_HASH = re.compile(r"^sha256:\s*([0-9a-f]{64})\s*$", re.MULTILINE)
REVIEW_VERDICT = re.compile(r"^verdict:\s*(safe|needs attention|blocked)\s*$", re.MULTILINE | re.IGNORECASE)
APPLY_TIMEOUT_SECONDS = 1800
PATCH_FOLDER = "patches"
HOST_OSES = ("linux",)
PATCH_ROUTES = ("infra-pr", "manual")
PROTECTED_KEYS = ("services", "ports", "interfaces")

Runner = Callable[..., subprocess.CompletedProcess[str]]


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
class Environment:
    world: str
    name: str
    tier: str
    node: str | None
    ssh_user: str | None
    targets: dict[str, Target] = field(default_factory=dict)
    host: dict[str, Any] | None = None


@dataclass(frozen=True)
class Node:
    name: str
    address: str
    online: bool
    ssh: bool


# --- descriptors ---------------------------------------------------------------------------------------------------


def workspace_root(environ: Mapping[str, str]) -> Path:
    configured: str = environ.get(ROOT_VARIABLE, "").strip()
    return Path(configured).expanduser() if configured else Path.home() / "Documents"


def descriptor_path(world: str, environ: Mapping[str, str]) -> Path:
    folder: str | None = VAULT_FOLDERS.get(world)
    if folder is None:
        raise UsageError(f"the {world} world has no remote environments (known: {', '.join(VAULT_FOLDERS)})")
    return workspace_root(environ) / "Personal-Vault" / folder / DESCRIPTOR_NAME


def parse_descriptor(world: str, data: Any) -> tuple[list[Environment], list[str]]:
    """The environments a descriptor defines, and every problem found in it."""
    problems: list[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("environments"), dict):
        return [], ['the file must be a JSON object with an "environments" object']
    unknown_top: set[str] = set(data) - {"environments"}
    if unknown_top:
        problems.append(f"unknown top-level keys: {', '.join(sorted(unknown_top))}")
    environments: list[Environment] = []
    for name, raw in data["environments"].items():
        where: str = f"{world}/{name}"
        if not NAME_PATTERN.match(name):
            problems.append(f"{where}: the name must be lowercase letters, digits, '.', '_' or '-'")
            continue
        if not isinstance(raw, dict):
            problems.append(f"{where}: must be an object")
            continue
        unknown: set[str] = set(raw) - {"tier", "node", "ssh_user", "targets", "host"}
        if unknown:
            problems.append(f"{where}: unknown keys: {', '.join(sorted(unknown))}")
        tier: Any = raw.get("tier")
        if tier not in TIERS:
            problems.append(f"{where}: tier must be one of {', '.join(TIERS)}")
            continue
        node: Any = raw.get("node")
        ssh_user: Any = raw.get("ssh_user")
        if tier != "local" and not (is_name(node) and is_name(ssh_user)):
            problems.append(f"{where}: a remote environment needs a node and an ssh_user, each a lowercase name")
            continue
        targets, target_problems = parse_targets(where, raw.get("targets", {}))
        problems += target_problems
        host, host_problems = parse_host(where, raw.get("host"))
        problems += host_problems
        environments.append(Environment(world, name, tier, node or None, ssh_user or None, targets, host))
    return environments, problems


def parse_host(where: str, raw: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """The optional `host` block: what the machine is, and what a patch must never touch (SSH, Tailscale)."""
    if raw is None:
        return None, []
    if not isinstance(raw, dict):
        return None, [f"{where}: host must be an object"]
    problems: list[str] = []
    unknown: set[str] = set(raw) - {"os", "distro", "release", "repo", "patch_route", "protected"}
    if unknown:
        problems.append(f"{where}: host has unknown keys: {', '.join(sorted(unknown))}")
    if raw.get("os") not in HOST_OSES:
        problems.append(f"{where}: host.os must be one of {', '.join(HOST_OSES)}")
    for key in ("distro", "release"):
        if key in raw and not is_name(raw[key]):
            problems.append(f"{where}: host.{key} must be a lowercase name")
    if "patch_route" in raw and raw["patch_route"] not in PATCH_ROUTES:
        problems.append(f"{where}: host.patch_route must be one of {', '.join(PATCH_ROUTES)}")
    if "repo" in raw and not (isinstance(raw["repo"], str) and re.fullmatch(r"[\w.-]+/[\w.-]+", raw["repo"])):
        problems.append(f"{where}: host.repo must look like owner/name")
    protected: Any = raw.get("protected", {})
    if not isinstance(protected, dict) or set(protected) - set(PROTECTED_KEYS):
        problems.append(f"{where}: host.protected must be an object with only {', '.join(PROTECTED_KEYS)}")
    else:
        for key, values in protected.items():
            if not (isinstance(values, list) and all(isinstance(value, str) and value for value in values)):
                problems.append(f"{where}: host.protected.{key} must be a list of strings")
    return (None if problems else dict(raw)), problems


def is_name(value: Any) -> bool:
    return isinstance(value, str) and NAME_PATTERN.match(value) is not None


def parse_targets(where: str, raw: Any) -> tuple[dict[str, Target], list[str]]:
    if not isinstance(raw, dict):
        return {}, [f"{where}: targets must be an object"]
    targets: dict[str, Target] = {}
    problems: list[str] = []
    for name, spec in raw.items():
        label: str = f"{where}/{name}"
        if not NAME_PATTERN.match(name) or not isinstance(spec, dict):
            problems.append(f"{label}: needs a lowercase name and an object")
            continue
        unknown: set[str] = set(spec) - {"kind", "host", "container", "port", "database", "user"}
        if unknown:
            problems.append(f"{label}: unknown keys: {', '.join(sorted(unknown))}")
        if spec.get("kind") not in KINDS:
            problems.append(f"{label}: kind must be one of {', '.join(KINDS)}")
            continue
        port: Any = spec.get("port")
        if not isinstance(port, int) or not 0 < port < 65536:
            problems.append(f"{label}: port must be a number from 1 to 65535")
            continue
        strings: dict[str, Any] = {key: spec.get(key) for key in ("database", "user")}
        missing: list[str] = [key for key, value in strings.items() if not isinstance(value, str) or not value]
        if missing:
            problems.append(f"{label}: missing {', '.join(missing)}")
            continue
        host: Any = spec.get("host")
        container: Any = spec.get("container")
        if (host is None) == (container is None):
            problems.append(f"{label}: set exactly one of host and container")
            continue
        # The host goes into the ssh -L argument and the container into a remote command: neither may look like an
        # option or carry shell syntax.
        if host is not None and not (isinstance(host, str) and HOST_PATTERN.match(host)):
            problems.append(f"{label}: host must be a hostname or an IP address")
            continue
        if container is not None and not (isinstance(container, str) and CONTAINER_PATTERN.match(container)):
            problems.append(f"{label}: container must be a container name")
            continue
        targets[name] = Target(
            name, spec["kind"], host or "", port, strings["database"], strings["user"], container or None
        )
    return targets, problems


def load_world(world: str, environ: Mapping[str, str]) -> tuple[list[Environment], list[str]]:
    path: Path = descriptor_path(world, environ)
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], []  # a world with no descriptor simply has no remote environments yet
    except json.JSONDecodeError as error:
        return [], [f"{path} is not valid JSON: {error}"]
    environments, problems = parse_descriptor(world, data)
    return environments, [f"{path}: {problem}" for problem in problems]


def find_environment(world: str, name: str, environ: Mapping[str, str]) -> Environment:
    environments, problems = load_world(world, environ)
    if problems:
        raise UsageError("the descriptor has problems; run `check`:\n" + "\n".join(problems))
    if not environments:
        raise UsageError(f"{world} has no environments: {descriptor_path(world, environ)} is missing or empty")
    environment: Environment | None = next((env for env in environments if env.name == name), None)
    if environment is None:
        known: str = ", ".join(env.name for env in environments)
        raise UsageError(f"{world} has no environment {name!r} (known: {known})")
    return environment


def resolve(reference: str, environ: Mapping[str, str]) -> tuple[Environment, Target]:
    parts: list[str] = reference.split("/")
    if len(parts) != 3:
        raise UsageError(f"expected <world>/<environment>/<target>, got {reference!r}")
    world, environment_name, target_name = parts
    environment: Environment = find_environment(world, environment_name, environ)
    target: Target | None = environment.targets.get(target_name)
    if target is None:
        known_targets: str = ", ".join(environment.targets) or "none"
        raise UsageError(f"{world}/{environment_name} has no target {target_name!r} (known: {known_targets})")
    return environment, target


# --- tailscale and the tunnel --------------------------------------------------------------------------------------


def tailscale_status(runner: Runner = subprocess.run) -> dict[str, Any]:
    if shutil.which("tailscale") is None:
        raise UsageError("tailscale is not installed on this machine")
    done = runner(["tailscale", "status", "--json"], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise UsageError(f"`tailscale status` failed: {done.stderr.strip() or done.stdout.strip()}")
    try:
        status: dict[str, Any] = json.loads(done.stdout)
    except json.JSONDecodeError as error:
        raise UsageError("`tailscale status --json` did not return JSON") from error
    if status.get("BackendState") != "Running":
        raise UsageError(f"Tailscale is {status.get('BackendState', 'not running')}; run `tailscale up` first")
    return status


def find_node(status: Mapping[str, Any], name: str) -> Node | None:
    """A peer by its machine name, matched on its MagicDNS label or host name, case-insensitively.

    The address comes from the status itself, so a broken MagicDNS setup on this machine does not matter.
    """
    wanted: str = name.lower()
    for peer in (status.get("Peer") or {}).values():
        label: str = str(peer.get("DNSName", "")).split(".", 1)[0].lower()
        if wanted not in (label, str(peer.get("HostName", "")).lower()):
            continue
        addresses: list[str] = [address for address in peer.get("TailscaleIPs") or [] if ":" not in address]
        if not addresses:
            return None
        return Node(name, addresses[0], bool(peer.get("Online")), bool(peer.get("sshHostKeys")))
    return None


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def ssh_command(node: Node, ssh_user: str, *, forward: str | None = None, remote: str | None = None) -> list[str]:
    """`ssh` to a node over Tailscale SSH, with the user's ssh config, keys and agent kept out of it.

    With `forward` it only holds a local port forward (`-N -L`); with `remote` it runs that command on the node.
    """
    known_hosts: Path = Path.home() / ".remote-env" / "known_hosts"
    command: list[str] = ["ssh", "-F", os.devnull]
    if forward is not None:
        command += ["-N", "-L", forward, "-o", "ExitOnForwardFailure=yes"]
    command += [
        # Tailscale SSH authenticates by tailnet identity: no key, so no SSH agent is ever asked.
        "-o",
        "IdentityAgent=none",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=15",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        f"UserKnownHostsFile={known_hosts}",
        f"{ssh_user}@{node.address}",
    ]
    if remote is not None:
        command.append(remote)
    return command


def tunnel_command(node: Node, ssh_user: str, target: Target, local_port: int) -> list[str]:
    return ssh_command(node, ssh_user, forward=f"127.0.0.1:{local_port}:{target.host}:{target.port}")


def sign_in_hint(stderr: str) -> str | None:
    """The sign-in link Tailscale SSH prints when its ACL rule uses `check` and the check has lapsed."""
    found: re.Match[str] | None = SIGN_IN_URL.search(stderr)
    return found.group(0) if found else None


def ssh_failure(node: Node, stderr: str, fallback: str) -> UsageError:
    link: str | None = sign_in_hint(stderr)
    if link:
        return UsageError(f"Tailscale SSH to {node.name} needs a browser sign-in: the user opens {link}, then retry")
    return UsageError(f"{fallback}: {stderr.strip() or 'no detail'}")


def run_on_node(
    node: Node, ssh_user: str, command: str, runner: Runner = subprocess.run, *, stdin_text: str | None = None
) -> str:
    # `input` and `stdin` cannot both be passed to subprocess.run, so a script on stdin replaces the DEVNULL.
    feed: dict[str, Any] = {"stdin": subprocess.DEVNULL} if stdin_text is None else {"input": stdin_text}
    done = runner(
        ssh_command(node, ssh_user, remote=command),
        **feed,
        capture_output=True,
        text=True,
        check=False,
        timeout=REMOTE_TIMEOUT_SECONDS,
    )
    if done.returncode != 0:
        raise ssh_failure(node, done.stderr, f"the command on {node.name} failed")
    return done.stdout


def container_address(node: Node, ssh_user: str, container: str, runner: Runner = subprocess.run) -> str:
    """The container's current address on the node's container networks, looked up over Tailscale SSH."""
    docker: str = run_on_node(node, ssh_user, DOCKER_PROBE, runner).strip()
    if docker == "none":
        raise UsageError(f"{ssh_user} on {node.name} can run neither docker nor `sudo -n docker`")
    template: str = shlex.quote("{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}")
    output: str = run_on_node(node, ssh_user, f"{docker} inspect --format {template} {shlex.quote(container)}", runner)
    addresses: list[str] = [address for address in output.split() if HOST_PATTERN.match(address)]
    if not addresses:
        raise UsageError(f"container {container!r} on {node.name} has no network address; is it running?")
    return addresses[0]


@contextmanager
def tunnel(node: Node, ssh_user: str, target: Target) -> Generator[int]:
    """A local port forwarded to the target through the node, open for the duration of the block."""
    (Path.home() / ".remote-env").mkdir(exist_ok=True)
    port: int = free_port()
    # stderr goes to a file, not a pipe: a waiting ssh (a sign-in check) would otherwise block the read.
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as errors:
        process = subprocess.Popen(
            tunnel_command(node, ssh_user, target, port),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=errors,
            text=True,
        )

        def stderr_text() -> str:
            errors.seek(0)
            return errors.read()

        try:
            deadline: float = time.monotonic() + TUNNEL_TIMEOUT_SECONDS
            while True:
                if process.poll() is not None:
                    raise ssh_failure(node, stderr_text(), f"the SSH tunnel to {node.name} closed")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=1):
                        pass
                    # ssh binds the port only after authenticating. If it has exited since, the listener that
                    # answered is another process that took the port first, and must never receive the password.
                    if process.poll() is not None:
                        continue
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise ssh_failure(node, stderr_text(), f"the SSH tunnel to {node.name} did not open in time")
                    time.sleep(0.25)
            yield port
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


# --- the tier gate -------------------------------------------------------------------------------------------------


SQL_TOKEN = re.compile(
    r"""(?P<line>--[^\n]*)"""
    r"""|(?P<block>/\*)"""
    r"""|(?P<escape>[Ee]'(?:[^'\\]|\\.|'')*'?)"""
    r"""|(?P<string>'(?:[^']|'')*'?)"""
    r"""|(?P<identifier>"(?:[^"]|"")*"?)"""
    r"""|(?P<dollar>\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$)""",
    re.DOTALL,
)


def strip_sql(sql: str) -> str:
    """The SQL without comments, string literals and quoted identifiers, so a keyword or `;` inside them is not
    mistaken for code. One left-to-right pass: whichever opens first wins, so `'--'` is a string, not a comment.

    Block comments nest, as in Postgres. An unterminated comment or literal swallows the rest, as Postgres would
    refuse it anyway.
    """
    out: list[str] = []
    position: int = 0
    while (match := SQL_TOKEN.search(sql, position)) is not None:
        out.append(sql[position : match.start()])
        kind: str | None = match.lastgroup
        end: int = match.end()
        if kind == "block":
            depth: int = 1
            while depth and end < len(sql):
                if sql.startswith("/*", end):
                    depth, end = depth + 1, end + 2
                elif sql.startswith("*/", end):
                    depth, end = depth - 1, end + 2
                else:
                    end += 1
            out.append(" ")
        elif kind == "dollar":
            closing: int = sql.find(match.group(), end)
            end = len(sql) if closing < 0 else closing + len(match.group())
            out.append("''")
        elif kind == "line":
            out.append(" ")
        else:
            out.append('""' if kind == "identifier" else "''")
        position = end
    out.append(sql[position:])
    return "".join(out)


def statements_of(sql: str) -> list[str]:
    """The SQL's statements, stripped of comments and literals, without empty ones."""
    return [statement.strip() for statement in strip_sql(sql).split(";") if statement.strip()]


def gate(environment: Environment, sql: str, *, approved: bool, write: bool) -> bool:
    """Whether the session is read-only. Raises RefusedError when the tier forbids the call.

    Exactly one statement is allowed: several in one call could COMMIT the read-only transaction and BEGIN READ WRITE.
    """
    statements: list[str] = statements_of(sql)
    if len(statements) != 1:
        raise RefusedError("send exactly one SQL statement per query")
    statement: str = statements[0]
    if environment.tier == "production":
        if write:
            raise RefusedError(f"{environment.world}/{environment.name} is production: writes are never allowed")
        if not approved:
            raise RefusedError(
                f"{environment.world}/{environment.name} is production: ask the user once this session, naming it,"
                " then pass --approved"
            )
    if not write:
        # One statement inside a READ ONLY transaction cannot leave it: a COMMIT or SET would only take effect after
        # the statement, and the connection closes then.
        return True
    if environment.tier == "nonprod":
        refuse_destructive(environment, statement)
    return False


def refuse_destructive(environment: Environment, statement: str) -> None:
    label: str = f"{environment.world}/{environment.name}"
    found: re.Match[str] | None = FORBIDDEN_WRITE_WORDS.search(statement)
    if found:
        raise RefusedError(f"{label} allows only non-destructive writes; refused because of {found.group(1).upper()}")
    # An UPDATE with no WHERE rewrites every row: destructive in effect, though it deletes nothing.
    # An upsert's ON CONFLICT DO UPDATE touches only the conflicting row, so it is not that UPDATE.
    plain: str = re.sub(r"\bdo\s+update\b", " ", statement, flags=re.IGNORECASE)
    if re.search(r"\bupdate\b", plain, re.IGNORECASE) and not re.search(r"\bwhere\b", plain, re.IGNORECASE):
        raise RefusedError(f"{label} allows only non-destructive writes; refused an UPDATE without WHERE")


# --- the query -----------------------------------------------------------------------------------------------------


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


def run_postgres(
    *, host: str, port: int, target: Target, password: str, sql: str, read_only: bool, connect: Callable[..., Any]
) -> dict[str, Any]:
    options: str = f"-c statement_timeout={STATEMENT_TIMEOUT_MS}"
    if read_only:
        options += " -c default_transaction_read_only=on"
    with connect(
        host=host,
        port=port,
        dbname=target.database,
        user=target.user,
        password=password,
        options=options,
        connect_timeout=15,
        application_name="remote-env",
    ) as connection:
        connection.read_only = read_only
        with connection.cursor() as cursor:
            cursor.execute(sql)
            if cursor.description is None:
                result: dict[str, Any] = {"columns": [], "rows": [], "row_count": cursor.rowcount, "truncated": False}
            else:
                columns: list[str] = [column.name for column in cursor.description]
                fetched: list[Sequence[Any]] = cursor.fetchmany(MAX_ROWS + 1)
                rows: list[dict[str, Any]] = [dict(zip(columns, row, strict=True)) for row in fetched[:MAX_ROWS]]
                result = {
                    "columns": columns,
                    "rows": rows,
                    "row_count": len(rows),
                    "truncated": len(fetched) > MAX_ROWS,
                }
        if not read_only:
            connection.commit()
    return result


def postgres_connect() -> Callable[..., Any]:
    # Imported only here, so list, check and the tests run without the driver installed.
    return importlib.import_module("psycopg").connect


def query(
    reference: str,
    sql: str,
    *,
    approved: bool,
    write: bool,
    environ: Mapping[str, str],
    store: secret_store.Store | None,
    connect: Callable[..., Any] | None = None,
    open_tunnel: Callable[..., Any] = tunnel,
    status_reader: Callable[[], Mapping[str, Any]] = tailscale_status,
    address_reader: Callable[[Node, str, str], str] = container_address,
    database: str | None = None,
) -> dict[str, Any]:
    environment, target = resolve(reference, environ)
    if database is not None:
        if not DATABASE_PATTERN.match(database):
            raise UsageError(f"database {database!r} must be letters, digits, '_', '.' or '-'")
        target = replace(target, database=database)
    read_only: bool = gate(environment, sql, approved=approved, write=write)
    if store is None:
        raise UsageError("no secret store on this machine; run `check`")
    password: str | None = store.get(reference)
    if password is None:
        raise UsageError(f"no password stored for {reference}; the user runs `secret set {reference}`")
    driver: Callable[..., Any] = connect or postgres_connect()
    header: dict[str, Any] = {
        "target": reference,
        "database": target.database,
        "tier": environment.tier,
        "read_only": read_only,
    }
    try:
        if environment.tier == "local":
            result = run_postgres(
                host=target.host,
                port=target.port,
                target=target,
                password=password,
                sql=sql,
                read_only=read_only,
                connect=driver,
            )
        else:
            node: Node = require_node(environment, status_reader())
            if target.container:
                target = replace(target, host=address_reader(node, environment.ssh_user or "", target.container))
            with open_tunnel(node, environment.ssh_user, target) as local_port:
                result = run_postgres(
                    host="127.0.0.1",
                    port=local_port,
                    target=target,
                    password=password,
                    sql=sql,
                    read_only=read_only,
                    connect=driver,
                )
    except UsageError, RefusedError:
        raise
    except Exception as error:  # the driver's own errors: report them masked, never with the password
        raise QueryError(mask(f"{type(error).__name__}: {error}", password)) from None
    return mask_values(header | result, password)


def require_node(environment: Environment, status: Mapping[str, Any]) -> Node:
    node: Node | None = find_node(status, environment.node or "")
    if node is None:
        raise UsageError(f"node {environment.node!r} is not in this tailnet")
    if not node.online:
        raise UsageError(f"node {environment.node!r} is offline")
    return node


# --- host probes and patch scripts ---------------------------------------------------------------------------------


def resolve_environment(reference: str, environ: Mapping[str, str]) -> Environment:
    world, _, name = reference.partition("/")
    if not world or not name or "/" in name:
        raise UsageError("use <world>/<env>, such as constelutions/production")
    environment: Environment = find_environment(world, name, environ)
    if environment.node is None or environment.ssh_user is None:
        raise UsageError(f"{reference} has no node to reach; for this machine use `local`")
    return environment


def gate_host(environment: Environment, *, approved: bool) -> None:
    if environment.tier == "production" and not approved:
        raise RefusedError(
            f"{environment.world}/{environment.name} is production: ask the user once this session, naming it,"
            " then pass --approved"
        )


def validate_probe(probe: str, argument: str | None) -> None:
    if probe not in PROBES:
        raise UsageError(f"unknown probe {probe!r} (known: {', '.join(PROBES)})")
    if PROBES[probe] and argument is None:
        raise UsageError(f"the {probe} probe needs --arg")
    if not PROBES[probe] and argument is not None:
        raise UsageError(f"the {probe} probe takes no --arg")
    if argument is not None and not PROBE_ARGUMENT.match(argument):
        raise UsageError("--arg may hold letters, digits and . _ : @ + / - only, and must not start with a dash")


def inspect_host(
    reference: str,
    probe: str,
    argument: str | None,
    *,
    approved: bool,
    environ: Mapping[str, str],
    status: Mapping[str, Any] | None = None,
    runner: Runner = subprocess.run,
) -> dict[str, Any]:
    """Run one shipped probe on the host, or on this machine for `local`. Read-only by construction."""
    validate_probe(probe, argument)
    try:
        script: str = PROBE_SCRIPT.read_text(encoding="utf-8")
    except OSError as error:
        raise UsageError(f"cannot read the probe script {PROBE_SCRIPT}: {error}") from error
    words: list[str] = [probe] if argument is None else [probe, argument]
    if reference == "local":
        done = runner(
            ["bash", "-s", "--", *words], input=script, capture_output=True, text=True, check=False, timeout=60
        )
        if done.returncode != 0:
            raise QueryError(f"the {probe} probe failed locally: {done.stderr.strip() or 'no detail'}")
        return {"where": "local", "probe": probe, "arg": argument, "output": done.stdout}
    environment: Environment = resolve_environment(reference, environ)
    gate_host(environment, approved=approved)
    node: Node = require_node(environment, status if status is not None else tailscale_status(runner))
    command: str = "bash -s -- " + " ".join(shlex.quote(word) for word in words)
    output: str = run_on_node(node, environment.ssh_user or "", command, runner, stdin_text=script)
    return {
        "where": f"{environment.world}/{environment.name}",
        "tier": environment.tier,
        "probe": probe,
        "arg": argument,
        "output": output,
    }


def reviewed_hash(path: Path) -> str:
    """The script's sha256, once `<script>.review.md` records that same hash with a verdict other than Blocked."""
    if not path.is_file():
        raise UsageError(f"{path} is not a file")
    digest: str = hashlib.sha256(path.read_bytes()).hexdigest()
    review: Path = path.with_name(path.name + ".review.md")
    if not review.is_file():
        raise RefusedError(f"{path.name} has no review: run the patch-review skill first")
    text: str = review.read_text(encoding="utf-8")
    recorded: re.Match[str] | None = REVIEW_HASH.search(text)
    if recorded is None or recorded.group(1) != digest:
        raise RefusedError(f"{path.name} changed since its review: run the patch-review skill again")
    verdict: re.Match[str] | None = REVIEW_VERDICT.search(text)
    if verdict is None:
        raise RefusedError(f"{review.name} has no verdict line (Safe, Needs attention or Blocked)")
    if verdict.group(1).lower() == "blocked":
        raise RefusedError(f"the review of {path.name} is Blocked: fix the script and review it again")
    return digest


def script_destination(destination: str) -> str:
    if not SCRIPT_DESTINATION.match(destination):
        raise UsageError("--dest must look like CVE-2026-1234/apply.sh")
    return f"{PATCH_FOLDER}/{destination}"


def scp_command(node: Node, ssh_user: str, source: Path, remote_path: str) -> list[str]:
    """`scp` with the same options as `ssh_command`: Tailscale identity, no agent, no ssh config."""
    base: list[str] = ssh_command(node, ssh_user)
    return ["scp", *base[1:-1], "-q", str(source), f"{base[-1]}:{remote_path}"]


def patch_target(reference: str, environ: Mapping[str, str], approved: bool) -> Environment:
    if reference == "local":
        raise UsageError("patch scripts run on this machine by hand: the user runs them, not the runner")
    environment: Environment = resolve_environment(reference, environ)
    gate_host(environment, approved=approved)
    return environment


def push_script(
    reference: str,
    file: str,
    destination: str,
    *,
    approved: bool,
    environ: Mapping[str, str],
    status: Mapping[str, Any] | None = None,
    runner: Runner = subprocess.run,
) -> dict[str, Any]:
    """Copy a reviewed script to `~/patches/<destination>` on the host (mode 700) and prove the copy is identical."""
    remote_path: str = script_destination(destination)
    environment: Environment = patch_target(reference, environ, approved)
    # Absolute, so a file name starting with a dash can never be read by scp as an option.
    path = Path(file).resolve()
    digest: str = reviewed_hash(path)
    node: Node = require_node(environment, status if status is not None else tailscale_status(runner))
    ssh_user: str = environment.ssh_user or ""
    folder: str = remote_path.rsplit("/", 1)[0]
    run_on_node(node, ssh_user, f"umask 077 && mkdir -p {shlex.quote(folder)}", runner)
    method: str = "scp"
    done = runner(
        scp_command(node, ssh_user, path, remote_path),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=REMOTE_TIMEOUT_SECONDS,
    )
    if done.returncode != 0:
        if sign_in_hint(done.stderr):
            raise ssh_failure(node, done.stderr, "scp failed")
        # Tailscale SSH may refuse the SFTP subsystem that current scp uses: stream the file through ssh instead.
        method = "ssh"
        run_on_node(
            node,
            ssh_user,
            f"umask 077 && cat > {shlex.quote(remote_path)}",
            runner,
            stdin_text=path.read_text(encoding="utf-8"),
        )
    quoted: str = shlex.quote(remote_path)
    listing: str = run_on_node(node, ssh_user, f"chmod 700 {quoted} && sha256sum {quoted}", runner)
    remote_digest: str = listing.split()[0] if listing.split() else ""
    if remote_digest != digest:
        raise QueryError(f"the copy on {node.name} differs from the reviewed script; nothing was run")
    return {
        "where": f"{environment.world}/{environment.name}",
        "path": f"~/{remote_path}",
        "sha256": digest,
        "method": method,
    }


def run_script(
    reference: str,
    file: str,
    destination: str,
    *,
    approved: bool,
    environ: Mapping[str, str],
    status: Mapping[str, Any] | None = None,
    runner: Runner = subprocess.run,
) -> int:
    """Run the pushed script with `sudo -n`, only when the host's copy still has the reviewed hash. Output streams."""
    remote_path: str = script_destination(destination)
    environment: Environment = patch_target(reference, environ, approved)
    digest: str = reviewed_hash(Path(file))
    node: Node = require_node(environment, status if status is not None else tailscale_status(runner))
    quoted: str = shlex.quote(remote_path)
    check_line: str = shlex.quote(f"{digest}  {remote_path}")
    command: str = f"echo {check_line} | sha256sum --check --status && sudo -n bash {quoted}"
    try:
        done = runner(
            ssh_command(node, environment.ssh_user or "", remote=command),
            stdin=subprocess.DEVNULL,
            check=False,
            timeout=APPLY_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise QueryError(
            f"{remote_path} was still running on {node.name} after {APPLY_TIMEOUT_SECONDS} s and the local ssh was"
            " stopped: look at the host before running anything else"
        ) from error
    return int(done.returncode)


# --- list and check ------------------------------------------------------------------------------------------------


def worlds_to_read(world: str | None) -> list[str]:
    if world is None:
        return list(VAULT_FOLDERS)
    if world not in VAULT_FOLDERS:
        raise UsageError(f"the {world} world has no remote environments (known: {', '.join(VAULT_FOLDERS)})")
    return [world]


def list_environments(
    world: str | None, environ: Mapping[str, str], store: secret_store.Store | None, status: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    listed: list[dict[str, Any]] = []
    for name in worlds_to_read(world):
        environments, problems = load_world(name, environ)
        for environment in environments:
            node: Node | None = find_node(status, environment.node) if status and environment.node else None
            listed.append(
                {
                    "reference": f"{environment.world}/{environment.name}",
                    "tier": environment.tier,
                    "node": environment.node,
                    "online": node.online if node else None,
                    "host": environment.host,
                    "targets": {
                        target.name: {
                            "kind": target.kind,
                            "database": target.database,
                            "reached_at": f"container {target.container}" if target.container else target.host,
                            "password_set": bool(
                                store and store.get(f"{environment.world}/{environment.name}/{target.name}")
                            ),
                        }
                        for target in environment.targets.values()
                    },
                }
            )
        listed += [{"world": name, "problem": problem} for problem in problems]
    return listed


def check(world: str | None, environ: Mapping[str, str], store_reason: str, has_store: bool) -> tuple[bool, list[str]]:
    lines: list[str] = []
    healthy: bool = True
    status: Mapping[str, Any] | None = None
    try:
        status = tailscale_status()
        lines.append("ready   tailscale     logged in and running")
    except UsageError as error:
        lines.append(f"needed  tailscale     {error}")
        healthy = False
    lines.append(f"{'ready ' if has_store else 'needed'}  secret store  {store_reason}")
    healthy = healthy and has_store
    for name in worlds_to_read(world):
        if not descriptor_path(name, environ).exists():
            lines.append(f"none    {name:<12}  no {DESCRIPTOR_NAME} in the Vault yet")
            continue
        environments, problems = load_world(name, environ)
        for problem in problems:
            lines.append(f"needed  {name:<12}  {problem}")
            healthy = False
        for environment in environments:
            if environment.tier == "local" or status is None:
                continue
            node: Node | None = find_node(status, environment.node or "")
            label: str = f"{name}/{environment.name}"
            if node is None:
                lines.append(f"needed  {label}  node {environment.node!r} is not in this tailnet")
                healthy = False
            elif not node.ssh:
                lines.append(f"needed  {label}  node {environment.node!r} does not offer Tailscale SSH (--ssh)")
                healthy = False
            else:
                state: str = "online" if node.online else "offline"
                lines.append(f"ready   {label}  node {environment.node!r} with Tailscale SSH, {state}")
    return healthy, lines


# --- secrets -------------------------------------------------------------------------------------------------------


def secret_command(action: str, reference: str, environ: Mapping[str, str], store: secret_store.Store | None) -> str:
    resolve(reference, environ)
    if store is None:
        raise UsageError("no secret store on this machine; run `check`")
    if action == "status":
        return f"{reference}: {'set' if store.get(reference) is not None else 'not set'}"
    if action == "delete":
        return f"{reference}: {'deleted' if store.delete(reference) else 'was not set'}"
    if not sys.stdin.isatty():
        raise UsageError("`secret set` needs a terminal: the user runs it, with `! uv run --script …`")
    first: str = getpass.getpass(f"Password for {reference}: ")
    if not first:
        raise UsageError("empty password; nothing stored")
    if getpass.getpass("Again: ") != first:
        raise UsageError("the two entries differ; nothing stored")
    store.put(reference, first)
    return f"{reference}: stored"


# --- command line --------------------------------------------------------------------------------------------------


def parse_arguments(arguments: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="remote_env.py", description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest="verb", required=True)
    for name in ("list", "check"):
        verb = verbs.add_parser(name)
        verb.add_argument("--world")
    secret = verbs.add_parser("secret")
    secret.add_argument("action", choices=("set", "status", "delete"))
    secret.add_argument("reference")
    run = verbs.add_parser("query")
    run.add_argument("reference")
    run.add_argument("--sql", required=True)
    run.add_argument("--database", help="another database on the target's instance (default: the target's own)")
    run.add_argument("--approved", action="store_true", help="the user approved this production environment")
    run.add_argument("--write", action="store_true", help="allow a non-destructive write (local and nonprod only)")
    probe = verbs.add_parser("inspect")
    probe.add_argument("reference", help="<world>/<env>, or local for this machine")
    probe.add_argument("--probe", required=True, choices=sorted(PROBES))
    probe.add_argument("--arg", help="the package, module, sysctl key or service the probe looks at")
    probe.add_argument("--approved", action="store_true", help="the user approved this production environment")
    for name in ("push", "run-script"):
        patch = verbs.add_parser(name)
        patch.add_argument("reference", help="<world>/<env>")
        patch.add_argument("--file", required=True, help="the reviewed script on this machine")
        patch.add_argument("--dest", required=True, help="CVE-2026-1234/apply.sh, under ~/patches on the host")
        patch.add_argument("--approved", action="store_true", help="the user approved this production environment")
    return parser.parse_args(arguments)


def main(arguments: Sequence[str] | None = None) -> int:
    options = parse_arguments(sys.argv[1:] if arguments is None else arguments)
    environ: Mapping[str, str] = os.environ
    store, store_reason = secret_store.open_store()
    try:
        if options.verb == "list":
            try:
                status: Mapping[str, Any] | None = tailscale_status()
            except UsageError:
                status = None
            print(json.dumps(list_environments(options.world, environ, store, status), indent=2))
            return 0
        if options.verb == "check":
            healthy, lines = check(options.world, environ, store_reason, store is not None)
            print("\n".join(lines))
            return 0 if healthy else 1
        if options.verb == "secret":
            print(secret_command(options.action, options.reference, environ, store))
            return 0
        if options.verb == "inspect":
            print(
                json.dumps(
                    inspect_host(
                        options.reference, options.probe, options.arg, approved=options.approved, environ=environ
                    ),
                    indent=2,
                )
            )
            return 0
        if options.verb == "push":
            pushed = push_script(
                options.reference, options.file, options.dest, approved=options.approved, environ=environ
            )
            print(json.dumps(pushed, indent=2))
            return 0
        if options.verb == "run-script":
            return run_script(options.reference, options.file, options.dest, approved=options.approved, environ=environ)
        result = query(
            options.reference,
            options.sql,
            approved=options.approved,
            write=options.write,
            environ=environ,
            store=store,
            database=options.database,
        )
        print(json.dumps(result, indent=2, default=str))
        return 0
    except RefusedError as error:
        print(json.dumps({"refused": True, "reason": str(error)}), file=sys.stderr)
        return 4
    except UsageError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except (QueryError, secret_store.StoreError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
