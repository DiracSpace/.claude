import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import onboard  # noqa: E402
import remote_env  # noqa: E402

ENVIRONMENT = remote_env.Environment("constelutions", "production", "production", "vps", "operator")
NODE = remote_env.Node("vps", "100.64.0.9", True, True)
INSPECT_LINE = "\t".join(
    [
        json.dumps("/pg-client"),
        json.dumps("postgres:17-alpine"),
        json.dumps({"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "5434"}]}),
        json.dumps({"coolify": {"IPAddress": "10.0.1.4"}}),
    ]
)
OTHER_LINE = "\t".join([json.dumps("/web"), json.dumps("nginx:1"), json.dumps({}), json.dumps({})])


class FakeNode:
    """Answers the remote commands onboarding sends, and records them with their stdin."""

    def __init__(self, *, docker: str = "docker", psql_code: int = 0, version: int = 180001) -> None:
        self.docker = docker
        self.version = version
        self.psql_code = psql_code
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, command, input=None, **kwargs):  # noqa: A002 - mirrors subprocess.run
        remote = command[-1]
        self.calls.append((remote, input))
        if remote == onboard.DOCKER_PROBE:
            return subprocess.CompletedProcess(command, 0, self.docker + "\n", "")
        if " inspect " in remote:
            body = INSPECT_LINE + ("\n" + OTHER_LINE if "$(" in remote else "")
            return subprocess.CompletedProcess(command, 0, body + "\n", "")
        if "POSTGRES_USER" in remote:
            return subprocess.CompletedProcess(command, 0, "postgres", "")
        if "server_version_num" in remote:
            return subprocess.CompletedProcess(command, 0, f"{self.version}\n", "")
        if " psql " in remote:
            return subprocess.CompletedProcess(command, self.psql_code, "", "ERROR: permission denied")
        raise AssertionError(f"unexpected remote command: {remote}")


class FakeStore:
    name = "fake"

    def __init__(self) -> None:
        self.secrets: dict[str, str] = {}

    def get(self, account):
        return self.secrets.get(account)

    def put(self, account, secret):
        self.secrets[account] = secret

    def delete(self, account):
        return self.secrets.pop(account, None) is not None


@pytest.fixture
def environ(tmp_path):
    folder = tmp_path / "Personal-Vault" / "Constelutions"
    folder.mkdir(parents=True)
    descriptor = {"environments": {"production": {"tier": "production", "node": "vps", "ssh_user": "operator"}}}
    (folder / "environments.json").write_text(json.dumps(descriptor), encoding="utf-8")
    return {"CLAUDE_WORKSPACE_ROOT": str(tmp_path)}


def remote(node: FakeNode) -> onboard.Remote:
    return onboard.Remote(ENVIRONMENT, NODE, node)


def test_discover_lists_only_postgres_containers_with_their_endpoint():
    found = onboard.discover(remote(FakeNode()))

    assert found == [
        {
            "container": "pg-client",
            "image": "postgres:17-alpine",
            "endpoint": "127.0.0.1:5434",
            "note": "published on the node's loopback",
            "exposed": False,
        }
    ]


def test_inspect_never_asks_for_the_container_environment():
    node = FakeNode()

    onboard.discover(remote(node))

    assert all(".Config.Env" not in command for command, _ in node.calls)


def test_docker_falls_back_to_passwordless_sudo():
    node = FakeNode(docker="sudo -n docker")

    onboard.discover(remote(node))

    assert any(command.startswith("sudo -n docker inspect") for command, _ in node.calls)


def test_no_docker_access_is_a_usage_error():
    with pytest.raises(remote_env.UsageError, match="neither docker"):
        onboard.discover(remote(FakeNode(docker="none")))


def test_plan_describes_the_change_with_the_verifier_redacted():
    plan = onboard.plan_postgres(remote(FakeNode()), "constelutions/production/client", "pg-client", "app", "claude_ro")
    sql = onboard.postgres.provisioning_sql(plan.role, onboard.postgres.REDACTED)

    text = onboard.describe(plan, sql)

    assert plan.entry == {"kind": "postgres", "host": "127.0.0.1", "port": 5434, "database": "app", "user": "claude_ro"}
    assert "SCRAM-SHA-256$" not in text
    assert "admin user postgres" in text
    assert "every table in every database" in text


def test_plan_refuses_a_container_name_that_could_inject():
    with pytest.raises(remote_env.UsageError, match="not a container name"):
        onboard.plan_postgres(remote(FakeNode()), "constelutions/production/c", "x; rm -rf /", "app", "claude_ro")


def test_apply_sends_only_the_verifier_stores_the_password_and_adds_the_target(environ):
    node = FakeNode()
    store = FakeStore()
    plan = onboard.plan_postgres(remote(node), "constelutions/production/client", "pg-client", "app", "claude_ro")

    onboard.apply_postgres(remote(node), plan, environ, store, password="generated-password-value")

    psql_command, sql = next(call for call in node.calls if " -f -" in call[0])
    assert "generated-password-value" not in psql_command
    assert sql is not None and "generated-password-value" not in sql and "SCRAM-SHA-256$" in sql
    assert store.secrets == {"constelutions/production/client": "generated-password-value"}
    descriptor_path = Path(environ["CLAUDE_WORKSPACE_ROOT"]) / "Personal-Vault" / "Constelutions" / "environments.json"
    descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    assert descriptor["environments"]["production"]["targets"]["client"]["port"] == 5434


def test_failed_sql_stores_nothing_and_leaves_the_descriptor(environ):
    node = FakeNode(psql_code=1)
    store = FakeStore()
    plan = onboard.plan_postgres(remote(node), "constelutions/production/client", "pg-client", "app", "claude_ro")

    with pytest.raises(remote_env.UsageError, match="permission denied"):
        onboard.apply_postgres(remote(node), plan, environ, store, password="generated-password-value")

    assert store.secrets == {}
    descriptor_path = Path(environ["CLAUDE_WORKSPACE_ROOT"]) / "Personal-Vault" / "Constelutions" / "environments.json"
    assert "targets" not in json.loads(descriptor_path.read_text(encoding="utf-8"))["environments"]["production"]


def test_plan_refuses_a_server_without_pg_read_all_data():
    with pytest.raises(remote_env.UsageError, match="older than 14"):
        onboard.plan_postgres(remote(FakeNode(version=130010)), "constelutions/production/c", "pg-client", "app", "ro")


def test_apply_runs_the_sql_against_the_maintenance_database(environ):
    node = FakeNode()
    plan = onboard.plan_postgres(remote(node), "constelutions/production/client", "pg-client", "app", "claude_ro")

    onboard.apply_postgres(remote(node), plan, environ, FakeStore(), password="generated-password-value")

    psql_command = next(command for command, _ in node.calls if " psql " in command and " -f -" in command)
    assert " -d postgres -f -" in psql_command
