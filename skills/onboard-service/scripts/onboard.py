# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Onboard a service in a remote environment, so the remote-env skill can query it read-only.

    discover <world>/<env>                                    list the Postgres containers on the environment's node
    postgres <world>/<env>/<target> --container C [--database D] [--role R] [--apply]
                                                              plan (default) or apply a read-only Postgres user
                                                              that reads every database on the instance
    elasticsearch <world>/<env>/<target> --url U --stream S... [--tier T] [--apply]
                                                              print the Kibana steps for a read-only API key, and
                                                              with --apply add the log target to the descriptor

`elasticsearch` never contacts the cluster: the user creates the key. For Postgres, everything goes over
Tailscale SSH, with the same descriptor, node lookup and secret store as the remote-env skill.
`postgres` without --apply changes nothing: it prints the plan, with the SQL's password verifier redacted.
With --apply it generates a password, sends Postgres only its SCRAM verifier (through `docker exec ... psql` on
stdin), stores the password in this machine's OS secret store, and adds the target to the private descriptor.
Nobody sees the password.

Exit codes: 0 done, 1 the remote step failed, 2 bad input.
"""

import argparse
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "remote-env" / "scripts"))

import elastic_logs  # noqa: E402
import kind_elasticsearch  # noqa: E402
import postgres  # noqa: E402
import remote_env  # noqa: E402
import secret_store  # noqa: E402

CONTAINER_PATTERN = remote_env.CONTAINER_PATTERN
DOCKER_PROBE = remote_env.DOCKER_PROBE
REMOTE_TIMEOUT_SECONDS = 120
# Only the fields onboarding needs: never the container's environment, which holds its admin password.
INSPECT_FORMAT = (
    "{{json .Name}}\t{{json .Config.Image}}\t{{json .NetworkSettings.Ports}}\t{{json .NetworkSettings.Networks}}"
)

Runner = Callable[..., subprocess.CompletedProcess[str]]


@dataclass(frozen=True)
class Container:
    name: str
    image: str
    ports: dict[str, Any] | None
    addresses: list[str]


class Remote:
    """Runs commands on one environment's node over Tailscale SSH."""

    def __init__(self, environment: remote_env.Environment, node: remote_env.Node, runner: Runner = subprocess.run):
        self.environment = environment
        self.node = node
        self._runner = runner
        self._docker: str | None = None

    def run(self, command: str, *, stdin: str | None = None, secret: str = "") -> str:
        done = self._runner(
            remote_env.ssh_command(self.node, self.environment.ssh_user or "", remote=command),
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
            timeout=REMOTE_TIMEOUT_SECONDS,
        )
        if done.returncode != 0:
            stderr: str = remote_env.mask(done.stderr, secret) if secret else done.stderr
            raise remote_env.ssh_failure(self.node, stderr, f"the command on {self.node.name} failed")
        return done.stdout

    def docker(self) -> str:
        if self._docker is None:
            found: str = self.run(DOCKER_PROBE).strip()
            if found == "none":
                raise remote_env.UsageError(
                    f"{self.environment.ssh_user} on {self.node.name} can run neither docker nor `sudo -n docker`"
                )
            self._docker = found
        return self._docker


def connect(reference: str, environ: Mapping[str, str], runner: Runner) -> tuple[remote_env.Environment, Remote]:
    world, _, name = reference.partition("/")
    environment: remote_env.Environment = remote_env.find_environment(world, name, environ)
    if environment.tier == "local":
        raise remote_env.UsageError("a local environment has no node to onboard through")
    if environment.node is None:
        raise remote_env.UsageError(f"{reference} has no node; add node and ssh_user to its descriptor first")
    node: remote_env.Node = remote_env.require_node(environment, remote_env.tailscale_status())
    return environment, Remote(environment, node, runner)


def parse_inspect(output: str) -> list[Container]:
    containers: list[Container] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        name, image, ports, networks = (json.loads(field) for field in line.split("\t"))
        addresses: list[str] = [network.get("IPAddress", "") for network in (networks or {}).values()]
        containers.append(Container(name.lstrip("/"), image, ports, addresses))
    return containers


def inspect(remote: Remote, names: Sequence[str] | None = None) -> list[Container]:
    docker: str = remote.docker()
    selection: str = " ".join(shlex.quote(name) for name in names) if names else f"$({docker} ps -q)"
    return parse_inspect(remote.run(f"{docker} inspect --format {shlex.quote(INSPECT_FORMAT)} {selection}"))


def discover(remote: Remote) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for container in inspect(remote):
        if "postgres" not in container.image.lower():
            continue
        try:
            endpoint: postgres.Endpoint | None = postgres.choose_endpoint(
                container.ports, container.addresses, container.name
            )
        except postgres.ProvisionError:
            endpoint = None
        found.append(
            {
                "container": container.name,
                "image": container.image,
                "endpoint": endpoint.shown if endpoint else None,
                "note": endpoint.note if endpoint else "not reachable from the node",
                "exposed": endpoint.exposed if endpoint else False,
            }
        )
    return found


def admin_user(remote: Remote, container: str) -> str:
    command: str = f"{remote.docker()} exec {shlex.quote(container)} sh -c 'printf %s \"${{POSTGRES_USER:-postgres}}\"'"
    user: str = remote.run(command).strip()
    if not postgres.ROLE_PATTERN.match(user):
        raise remote_env.UsageError(f"the container's admin user {user!r} is not a plain role name")
    return user


def server_version(remote: Remote, container: str, admin: str) -> int:
    command: str = (
        f"{remote.docker()} exec {shlex.quote(container)} psql -X -At -U {shlex.quote(admin)}"
        f" -d {postgres.DEFAULT_DATABASE} -c 'show server_version_num'"
    )
    output: str = remote.run(command).strip()
    if not output.isdigit():
        raise remote_env.UsageError(f"could not read the server version from {container}: {output!r}")
    return int(output)


@dataclass(frozen=True)
class Plan:
    reference: str
    container: str
    admin: str
    role: str
    database: str
    endpoint: postgres.Endpoint
    entry: dict[str, Any]


def plan_postgres(remote: Remote, reference: str, container: str, database: str, role: str) -> Plan:
    if not CONTAINER_PATTERN.match(container):
        raise remote_env.UsageError(f"container {container!r} is not a container name")
    postgres.validate(role, database)
    found: list[Container] = inspect(remote, [container])
    if not found:
        raise remote_env.UsageError(f"no container {container!r} on {remote.node.name}; run `discover`")
    endpoint: postgres.Endpoint = postgres.choose_endpoint(found[0].ports, found[0].addresses, container)
    admin: str = admin_user(remote, container)
    if server_version(remote, container, admin) < postgres.MINIMUM_VERSION:
        raise remote_env.UsageError(f"{container} runs Postgres older than 14, which has no pg_read_all_data role")
    entry: dict[str, Any] = postgres.target_entry(endpoint, database, role)
    return Plan(reference, container, admin, role, database, endpoint, entry)


def describe(plan: Plan, sql: str) -> str:
    lines: list[str] = [
        f"Onboard {plan.reference}: a read-only Postgres user for the whole instance",
        f"- container: {plan.container} (admin user {plan.admin}, through docker exec on the node)",
        "- reads: every table in every database on the instance, now and later (pg_read_all_data); never writes",
        f"- default database for queries: {plan.database} (another one with `remote_env.py query --database`)",
        f"- role: {plan.role}, password generated here, stored in this machine's secret store, never shown",
        f"- tunnel endpoint on the node: {plan.endpoint.shown} ({plan.endpoint.note})",
        f"- descriptor target: {json.dumps(plan.entry)}",
        "",
        "SQL, run in one transaction:",
        sql,
    ]
    if plan.endpoint.exposed:
        lines.insert(0, "WARNING: this instance's port is published on every interface.")
    return "\n".join(lines)


def apply_postgres(
    remote: Remote, plan: Plan, environ: Mapping[str, str], store: secret_store.Store, password: str | None = None
) -> str:
    password = password or postgres.new_password()
    verifier: str = postgres.scram_verifier(password)
    sql: str = postgres.provisioning_sql(plan.role, verifier)
    psql: str = (
        f"{remote.docker()} exec -i {shlex.quote(plan.container)} psql -X -q -1 -v ON_ERROR_STOP=1"
        f" -U {shlex.quote(plan.admin)} -d {postgres.DEFAULT_DATABASE} -f -"
    )
    remote.run(psql, stdin=sql, secret=verifier)
    store.put(plan.reference, password)
    world, environment, target = plan.reference.split("/")
    descriptor: dict[str, Any] = json.loads(remote_env.descriptor_path(world, environ).read_text(encoding="utf-8"))
    postgres.add_target(descriptor, environment, target, plan.entry)
    path: Path = remote_env.save_descriptor(world, descriptor, environ)
    return f"{plan.reference}: role {plan.role} provisioned, password stored, target added to {path}"


def onboard_logs(
    reference: str,
    url: str,
    streams: Sequence[str],
    tier: str | None,
    environ: Mapping[str, str],
    *,
    apply: bool,
) -> str:
    world, name, target = reference.split("/")
    path: Path = remote_env.descriptor_path(world, environ)
    environments, problems = remote_env.load_world(world, environ)
    if problems:
        raise remote_env.UsageError("the descriptor has problems; run remote_env `check`:\n" + "\n".join(problems))
    existing: remote_env.Environment | None = next((env for env in environments if env.name == name), None)
    if existing is None and tier is None:
        raise remote_env.UsageError(f"{world}/{name} is new: pass --tier {'|'.join(remote_env.TIERS)}")
    if existing is not None and tier not in (None, existing.tier):
        raise remote_env.UsageError(f"{world}/{name} is already {existing.tier}, not {tier}")
    host: str = urlsplit(url).hostname or ""
    if ".kb." in host:
        raise remote_env.UsageError(f"{host} is Kibana; the Elasticsearch address is {host.replace('.kb.', '.es.', 1)}")
    previous: remote_env.Target | remote_env.LogTarget | None = existing.targets.get(target) if existing else None
    if previous is not None and not isinstance(previous, remote_env.LogTarget):
        raise remote_env.UsageError(f"{reference} is already a {previous.kind} target; choose another name")
    effective: str = existing.tier if existing else str(tier)
    entry: dict[str, Any] = elastic_logs.target_entry(url, streams)
    descriptor: dict[str, Any] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"environments": {}}
    elastic_logs.add_target(descriptor, name, effective, target, entry)
    _, problems = remote_env.parse_descriptor(world, descriptor)
    if problems:
        raise remote_env.UsageError("\n".join(problems))
    shown: str = elastic_logs.describe(reference, effective, entry, kind_elasticsearch.KEY_DAYS)
    if previous is not None:
        shown = f"REPLACES the current target: {previous.url}, streams {', '.join(previous.streams)}\n{shown}"
    if not apply:
        return f"{shown}\n\nNothing changed. Run again with --apply to add the target to {path}."
    remote_env.save_descriptor(world, descriptor, environ)
    return f"{shown}\n\nTarget added to {path}."


def parse_arguments(arguments: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="onboard.py", description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest="verb", required=True)
    found = verbs.add_parser("discover")
    found.add_argument("environment", help="<world>/<env>")
    pg = verbs.add_parser("postgres")
    pg.add_argument("reference", help="<world>/<env>/<target>")
    pg.add_argument("--container", required=True)
    pg.add_argument("--database", default="postgres", help="the target's default database for queries")
    pg.add_argument("--role", default="claude_ro", help="the instance-wide read-only user to create")
    pg.add_argument("--apply", action="store_true", help="make the change shown by the plan")
    logs = verbs.add_parser("elasticsearch")
    logs.add_argument("reference", help="<world>/<env>/<target>")
    logs.add_argument("--url", required=True, help="the deployment's public Elasticsearch endpoint")
    logs.add_argument("--stream", action="append", required=True, help="a log data stream it may read, repeatable")
    logs.add_argument("--tier", choices=remote_env.TIERS, help="required when the environment is new")
    logs.add_argument("--apply", action="store_true", help="add the target to the descriptor")
    return parser.parse_args(arguments)


def main(arguments: Sequence[str] | None = None, runner: Runner = subprocess.run) -> int:
    options = parse_arguments(sys.argv[1:] if arguments is None else arguments)
    environ: Mapping[str, str] = os.environ
    try:
        if options.verb == "discover":
            _, remote = connect(options.environment, environ, runner)
            print(json.dumps(discover(remote), indent=2))
            return 0
        reference: str = options.reference
        if reference.count("/") != 2 or not remote_env.NAME_PATTERN.match(reference.rsplit("/", 1)[1]):
            raise remote_env.UsageError(f"expected <world>/<env>/<target> with a lowercase target, got {reference!r}")
        if options.verb == "elasticsearch":
            print(onboard_logs(reference, options.url, options.stream, options.tier, environ, apply=options.apply))
            return 0
        _, remote = connect(reference.rsplit("/", 1)[0], environ, runner)
        plan: Plan = plan_postgres(remote, reference, options.container, options.database, options.role)
        if not options.apply:
            print(describe(plan, postgres.provisioning_sql(plan.role, postgres.REDACTED)))
            print("\nNothing changed. Run again with --apply after the user approves this plan.")
            return 0
        store, reason = secret_store.open_store()
        if store is None:
            raise remote_env.UsageError(f"no secret store on this machine: {reason}")
        print(apply_postgres(remote, plan, environ, store))
        return 0
    except (remote_env.UsageError, postgres.ProvisionError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except (secret_store.StoreError, subprocess.TimeoutExpired) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
