# /// script
# requires-python = ">=3.14"
# dependencies = ["elasticsearch>=8.19,<9", "psycopg[binary]>=3.2,<4"]
#
# [tool.uv]
# exclude-newer = "7 days"
# ///
"""Reach a world's remote environments and query their databases and logs without seeing a credential.

    list [--world W]                                   environments, tiers, nodes and whether each secret is set
    check [--world W]                                  validate the descriptors, Tailscale and the secret store
    secret set|status|delete <world>/<env>/<target>    keep a target's password in the OS secret store
    query [--approved] [--write] [--database D] <world>/<env>/<target> --sql "..."
                                                       run SQL through a Tailscale SSH tunnel, print rows as JSON
    logs [--approved] [--since 1h] [--until T] [--export] <world>/<env>/<target> --esql "..."
                                                       run ES|QL over HTTPS on a log target, print rows as JSON;
                                                       --export saves them under <root>/dumps/remote-env/ instead
    exports list|delete [NAME]                         the log exports still on disk
    sdlc-connections [--world W] [--apply]             plan or write the sdlc connections that point to the targets

Descriptors are private: `<root>/Personal-Vault/<World>/environments.json`, one per world, never holding a secret.
Passwords live in Windows DPAPI or the Linux Secret Service (`secret_store.py`). `secret set` reads the password
with a hidden prompt, so only the user can type it.

Tiers:
    local       this machine; read-only unless --write
    nonprod     read-only unless --write; with --write, DDL and destructive statements are refused
    production  refused without --approved; always a read-only session, so the database rejects every write

Each kind of target has its own module: `kind_postgres.py` and `kind_elasticsearch.py`. Logs are read-only in every
tier, and exporting production logs needs the same --approved as reading them.

Exit codes: 0 done, 1 a check found problems or the query failed, 2 bad input, 4 refused by the tier.
"""

import argparse
import datetime as dt
import getpass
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
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import exports
import key_expiry
import kind_elasticsearch
import sdlc_bridge
import secret_store
from kind_postgres import gate, postgres_connect, run_postgres
from model import (
    TIERS,
    Environment,
    LogTarget,
    QueryError,
    RefusedError,
    Target,
    UsageError,
    mask,
    mask_values,
)
from output import MAX_ERROR_CHARS, serialize

ROOT_VARIABLE = "CLAUDE_WORKSPACE_ROOT"
VAULT_FOLDERS = {"edwire": "EdWire", "constelutions": "Constelutions"}
DESCRIPTOR_NAME = "environments.json"
KINDS = ("postgres", kind_elasticsearch.KIND)
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
TUNNEL_TIMEOUT_SECONDS = 20.0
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

Runner = Callable[..., subprocess.CompletedProcess[str]]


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
        unknown: set[str] = set(raw) - {"tier", "node", "ssh_user", "targets"}
        if unknown:
            problems.append(f"{where}: unknown keys: {', '.join(sorted(unknown))}")
        tier: Any = raw.get("tier")
        if tier not in TIERS:
            problems.append(f"{where}: tier must be one of {', '.join(TIERS)}")
            continue
        node: Any = raw.get("node")
        ssh_user: Any = raw.get("ssh_user")
        named_node: bool = is_name(node) and is_name(ssh_user)
        nodeless: bool = node is None and ssh_user is None and only_log_targets(raw.get("targets"))
        if tier != "local" and not (named_node or nodeless):
            problems.append(
                f"{where}: a remote environment needs a node and an ssh_user, each a lowercase name,"
                " unless every target is reached over HTTPS"
            )
            continue
        targets, target_problems = parse_targets(where, raw.get("targets", {}), tier)
        problems += target_problems
        environments.append(Environment(world, name, tier, node or None, ssh_user or None, targets))
    return environments, problems


def is_name(value: Any) -> bool:
    return isinstance(value, str) and NAME_PATTERN.match(value) is not None


def only_log_targets(raw: Any) -> bool:
    return (
        isinstance(raw, dict)
        and bool(raw)
        and all(isinstance(spec, dict) and spec.get("kind") == kind_elasticsearch.KIND for spec in raw.values())
    )


def parse_targets(where: str, raw: Any, tier: str) -> tuple[dict[str, Target | LogTarget], list[str]]:
    if not isinstance(raw, dict):
        return {}, [f"{where}: targets must be an object"]
    targets: dict[str, Target | LogTarget] = {}
    problems: list[str] = []
    for name, spec in raw.items():
        label: str = f"{where}/{name}"
        if not NAME_PATTERN.match(name) or not isinstance(spec, dict):
            problems.append(f"{label}: needs a lowercase name and an object")
            continue
        if spec.get("kind") == kind_elasticsearch.KIND:
            logs, log_problems = kind_elasticsearch.parse_target(label, name, spec, tier)
            problems += log_problems
            if logs:
                targets[name] = logs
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


def save_descriptor(world: str, descriptor: Mapping[str, Any], environ: Mapping[str, str]) -> Path:
    path: Path = descriptor_path(world, environ)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(descriptor, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)
    return path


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


def resolve(reference: str, environ: Mapping[str, str]) -> tuple[Environment, Target | LogTarget]:
    parts: list[str] = reference.split("/")
    if len(parts) != 3:
        raise UsageError(f"expected <world>/<environment>/<target>, got {reference!r}")
    world, environment_name, target_name = parts
    environment: Environment = find_environment(world, environment_name, environ)
    target: Target | LogTarget | None = environment.targets.get(target_name)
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


def run_on_node(node: Node, ssh_user: str, command: str, runner: Runner = subprocess.run) -> str:
    done = runner(
        ssh_command(node, ssh_user, remote=command),
        stdin=subprocess.DEVNULL,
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


# --- the query -----------------------------------------------------------------------------------------------------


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
    if isinstance(target, LogTarget):
        raise UsageError(f"{reference} holds logs: use `logs {reference} --esql ...`")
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
        raise QueryError(mask(f"{type(error).__name__}: {error}", password)[:MAX_ERROR_CHARS]) from None
    return mask_values(header | result, password)


def query_logs(
    reference: str,
    esql: str,
    *,
    approved: bool,
    environ: Mapping[str, str],
    store: secret_store.Store | None,
    now: dt.datetime,
    since: str | None = None,
    until: str | None = None,
    export: bool = False,
    cell_chars: int = kind_elasticsearch.DEFAULT_CELL_CHARS,
    connect: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    environment, target = resolve(reference, environ)
    if not isinstance(target, LogTarget):
        raise UsageError(f"{reference} is a {target.kind} database: use `query {reference} --sql ...`")
    kind_elasticsearch.gate(environment, target, esql, approved=approved)
    window: kind_elasticsearch.Window = kind_elasticsearch.parse_window(since, until, now)
    if store is None:
        raise UsageError("no secret store on this machine; run `check`")
    key: str | None = store.get(reference)
    if key is None:
        raise UsageError(f"no API key stored for {reference}; the user runs `secret set {reference}`")
    header: dict[str, Any] = {
        "target": reference,
        "tier": environment.tier,
        "since": kind_elasticsearch.stamp(window.since),
        "until": kind_elasticsearch.stamp(window.until),
    }
    if not export:
        return header | kind_elasticsearch.run(target, key, esql, window, cell_chars=cell_chars, connect=connect)
    limit: int = kind_elasticsearch.MAX_EXPORT_ROWS
    fetched: dict[str, Any] = kind_elasticsearch.fetch(target, key, esql, window, limit, connect)
    rows: list[dict[str, Any]] = fetched["rows"]
    if not rows:
        return header | {"exported_to": None, "row_count": 0}
    path: Path = exports.write(workspace_root(environ), reference, rows, now)
    return header | {
        "exported_to": str(path),
        "row_count": len(rows),
        "truncated": len(rows) >= limit,
        "is_partial": fetched["is_partial"],
        "delete_when_resolved": f"exports delete {path.name}",
    }


def require_node(environment: Environment, status: Mapping[str, Any]) -> Node:
    node: Node | None = find_node(status, environment.node or "")
    if node is None:
        raise UsageError(f"node {environment.node!r} is not in this tailnet")
    if not node.online:
        raise UsageError(f"node {environment.node!r} is offline")
    return node


# --- list and check ------------------------------------------------------------------------------------------------


def worlds_to_read(world: str | None) -> list[str]:
    if world is None:
        return list(VAULT_FOLDERS)
    if world not in VAULT_FOLDERS:
        raise UsageError(f"the {world} world has no remote environments (known: {', '.join(VAULT_FOLDERS)})")
    return [world]


def describe_target(reference: str, target: Target | LogTarget, secret_set: bool) -> dict[str, Any]:
    if isinstance(target, LogTarget):
        expires: dt.date | None = key_expiry.read(reference)
        return {
            "kind": target.kind,
            "streams": list(target.streams),
            "reached_at": target.url,
            "key_expires": expires.isoformat() if expires else None,
            "key_set": secret_set,
        }
    return {
        "kind": target.kind,
        "database": target.database,
        "reached_at": f"container {target.container}" if target.container else target.host,
        "password_set": secret_set,
    }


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
                    "targets": {
                        target.name: describe_target(reference, target, bool(store and store.get(reference)))
                        for target in environment.targets.values()
                        for reference in (f"{environment.world}/{environment.name}/{target.name}",)
                    },
                }
            )
        listed += [{"world": name, "problem": problem} for problem in problems]
    return listed


def check_log_targets(
    environment: Environment, store: secret_store.Store | None, today: dt.date
) -> tuple[bool, list[str]]:
    healthy: bool = True
    lines: list[str] = []
    for target in environment.targets.values():
        if not isinstance(target, LogTarget):
            continue
        reference: str = f"{environment.world}/{environment.name}/{target.name}"
        good, state = kind_elasticsearch.key_state(key_expiry.read(reference), today)
        if store is not None and store.get(reference) is None:
            good, state = False, f"no API key stored; the user runs `secret set {reference}`"
        healthy = healthy and good
        lines.append(f"{'ready ' if good else 'needed'}  {reference}  {state}")
    return healthy, lines


def check(
    world: str | None,
    environ: Mapping[str, str],
    store_reason: str,
    has_store: bool,
    store: secret_store.Store | None = None,
    today: dt.date | None = None,
) -> tuple[bool, list[str]]:
    lines: list[str] = []
    healthy: bool = True
    status: Mapping[str, Any] | None = None
    try:
        status = tailscale_status()
        lines.append("ready   tailscale     logged in and running")
    except UsageError as error:
        needs_node: bool = any(env.node for name in worlds_to_read(world) for env in load_world(name, environ)[0])
        lines.append(f"{'needed' if needs_node else 'unused'}  tailscale     {error}")
        healthy = not needs_node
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
            logs_healthy, log_lines = check_log_targets(environment, store, today or dt.date.today())
            healthy = healthy and logs_healthy
            lines += log_lines
            if environment.tier == "local" or environment.node is None or status is None:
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
    now: dt.datetime = dt.datetime.now(dt.UTC)
    lines += [
        f"cleanup {exports.describe(path, now)}; delete it when its issue is resolved"
        for path in exports.listed(workspace_root(environ))
    ]
    return healthy, lines


# --- secrets -------------------------------------------------------------------------------------------------------


def set_api_key(
    reference: str, environ: Mapping[str, str], store: secret_store.Store, today: dt.date, ask: Callable[[str], str]
) -> str:
    """Stores a key and records its expiry, together: a date recorded earlier would vouch for the key it replaces.
    Only production insists on a date; elsewhere a read-only key may never expire."""
    required: bool = resolve(reference, environ)[0].tier == "production"
    key: str = getpass.getpass(f"API key for {reference} (Kibana's Encoded format): ").strip()
    problem: str | None = kind_elasticsearch.key_problem(key)
    if problem:
        raise UsageError(f"{problem}; nothing stored")
    note: str = "required in production" if required else "Enter if it never expires"
    typed: str = ask(f"Expires on, as YYYY-MM-DD ({note}): ").strip()
    if required and not typed:
        raise UsageError("a production key needs an expiry date; nothing stored")
    try:
        expires: dt.date | None = dt.date.fromisoformat(typed) if typed else None
    except ValueError:
        raise UsageError(f"{typed!r} is not a date; nothing stored") from None
    if expires is not None and expires <= today:
        raise UsageError(f"{expires} is not in the future; nothing stored")
    store.put(reference, key)
    key_expiry.record(reference, expires)
    return f"{reference}: stored, {f'expires on {expires}' if expires else 'no expiry date'}"


def secret_command(action: str, reference: str, environ: Mapping[str, str], store: secret_store.Store | None) -> str:
    _, target = resolve(reference, environ)
    if store is None:
        raise UsageError("no secret store on this machine; run `check`")
    if action == "status":
        return f"{reference}: {'set' if store.get(reference) is not None else 'not set'}"
    if action == "delete":
        deleted: bool = store.delete(reference)
        key_expiry.record(reference, None)
        return f"{reference}: {'deleted' if deleted else 'was not set'}"
    if not sys.stdin.isatty():
        raise UsageError("`secret set` needs a terminal: the user runs it in their own, not in the chat")
    if isinstance(target, LogTarget):
        return set_api_key(reference, environ, store, dt.date.today(), input)
    first: str = getpass.getpass(f"Password for {reference}: ")
    if not first:
        raise UsageError("empty password; nothing stored")
    if getpass.getpass("Again: ") != first:
        raise UsageError("the two entries differ; nothing stored")
    store.put(reference, first)
    return f"{reference}: stored"


# --- command line --------------------------------------------------------------------------------------------------


def positive(text: str) -> int:
    value: int = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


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
    logs = verbs.add_parser("logs")
    logs.add_argument("reference")
    logs.add_argument("--esql", required=True)
    logs.add_argument("--since", help="how far back: 30m, 6h, 2d or an ISO time (default: 1h)")
    logs.add_argument("--until", help="where the window ends, in the same forms (default: now)")
    logs.add_argument("--approved", action="store_true", help="the user approved this production environment")
    logs.add_argument("--export", action="store_true", help="save up to 10,000 rows to a file")
    logs.add_argument(
        "--cell-chars",
        type=positive,
        default=kind_elasticsearch.DEFAULT_CELL_CHARS,
        help="shorten each printed value to this many characters",
    )
    exported = verbs.add_parser("exports")
    exported.add_argument("action", choices=("list", "delete"))
    exported.add_argument("name", nargs="?")
    bridge = verbs.add_parser("sdlc-connections")
    bridge.add_argument("--world")
    bridge.add_argument("--apply", action="store_true", help="write what the plan shows")
    return parser.parse_args(arguments)


def exports_command(action: str, name: str | None, root: Path) -> str:
    if action == "delete":
        if name is None:
            raise UsageError("name the export to delete, as `exports list` prints it")
        return f"deleted {exports.delete(root, name)}"
    found: list[Path] = exports.listed(root)
    now: dt.datetime = dt.datetime.now(dt.UTC)
    return "\n".join(exports.describe(path, now) for path in found) or "no exports on disk"


def sdlc_command(world: str | None, environ: Mapping[str, str], *, apply: bool) -> str:
    environments: list[Environment] = []
    for name in worlds_to_read(world):
        found, problems = load_world(name, environ)
        if problems:
            raise UsageError("the descriptor has problems; run `check`:\n" + "\n".join(problems))
        environments += found
    files: list[sdlc_bridge.PlannedFile] = sdlc_bridge.plan(environments, environ)
    lines: list[str] = sdlc_bridge.write(files) if apply else [file.describe() for file in files]
    if not apply:
        lines.append("Nothing changed. Run again with --apply to write the files marked create or update.")
    return "\n".join(lines)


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
            healthy, lines = check(options.world, environ, store_reason, store is not None, store)
            print("\n".join(lines))
            return 0 if healthy else 1
        if options.verb == "secret":
            print(secret_command(options.action, options.reference, environ, store))
            return 0
        if options.verb == "exports":
            print(exports_command(options.action, options.name, workspace_root(environ)))
            return 0
        if options.verb == "sdlc-connections":
            print(sdlc_command(options.world, environ, apply=options.apply))
            return 0
        if options.verb == "logs":
            found = query_logs(
                options.reference,
                options.esql,
                approved=options.approved,
                environ=environ,
                store=store,
                now=dt.datetime.now(dt.UTC),
                since=options.since,
                until=options.until,
                export=options.export,
                cell_chars=options.cell_chars,
            )
            print(serialize(found))
            return 0
        result = query(
            options.reference,
            options.sql,
            approved=options.approved,
            write=options.write,
            environ=environ,
            store=store,
            database=options.database,
        )
        print(serialize(result))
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
