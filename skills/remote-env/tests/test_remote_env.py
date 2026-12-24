import json
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import kind_postgres  # noqa: E402
import model  # noqa: E402
import output  # noqa: E402
import remote_env  # noqa: E402

DESCRIPTOR = {
    "environments": {
        "local": {
            "tier": "local",
            "targets": {
                "app": {"kind": "postgres", "host": "localhost", "port": 5432, "database": "app", "user": "me"}
            },
        },
        "qa": {
            "tier": "nonprod",
            "node": "qa-box",
            "ssh_user": "operator",
            "targets": {
                "app": {"kind": "postgres", "host": "127.0.0.1", "port": 5433, "database": "app", "user": "ro"}
            },
        },
        "production": {
            "tier": "production",
            "node": "prod-box",
            "ssh_user": "operator",
            "targets": {
                "app": {"kind": "postgres", "host": "127.0.0.1", "port": 5434, "database": "app", "user": "ro"}
            },
        },
    }
}

STATUS = {
    "BackendState": "Running",
    "Peer": {
        "a": {
            "DNSName": "prod-box.tail1234.ts.net.",
            "HostName": "prod-box",
            "TailscaleIPs": ["100.64.0.2", "fd7a::2"],
            "Online": True,
            "sshHostKeys": ["ssh-ed25519 AAAA"],
        },
        "b": {
            "DNSName": "qa-box.tail1234.ts.net.",
            "HostName": "QA-Box",
            "TailscaleIPs": ["100.64.0.3"],
            "Online": False,
        },
    },
}

PASSWORD = "s3cret-value"


class FakeStore:
    name = "fake"

    def __init__(self, secrets: dict[str, str] | None = None) -> None:
        self.secrets: dict[str, str] = dict(secrets or {})

    def get(self, account: str) -> str | None:
        return self.secrets.get(account)

    def put(self, account: str, secret: str) -> None:
        self.secrets[account] = secret

    def delete(self, account: str) -> bool:
        return self.secrets.pop(account, None) is not None


class FakeColumn:
    def __init__(self, name: str) -> None:
        self.name = name


class FakeCursor:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection
        self.description = None
        self.rowcount = -1
        self._rows: list[tuple] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql: str) -> None:
        self.connection.executed.append(sql)
        if self.connection.error:
            raise self.connection.error
        self.description = [FakeColumn("value")]
        self._rows = self.connection.rows

    def fetchmany(self, size: int) -> list[tuple]:
        return self._rows[:size]


class FakeConnection:
    def __init__(self, rows: list[tuple], error: Exception | None = None) -> None:
        self.rows = rows
        self.error = error
        self.executed: list[str] = []
        self.kwargs: dict = {}
        self.read_only: bool | None = None
        self.committed = False

    def __call__(self, **kwargs):
        self.kwargs = kwargs
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self.committed = True


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    folder = tmp_path / "Personal-Vault" / "Constelutions"
    folder.mkdir(parents=True)
    (folder / "environments.json").write_text(json.dumps(DESCRIPTOR), encoding="utf-8")
    return {"CLAUDE_WORKSPACE_ROOT": str(tmp_path)}


OPENED_TUNNELS: list[tuple] = []


@contextmanager
def fake_tunnel(node, ssh_user, target):
    OPENED_TUNNELS.append((node, ssh_user, target))
    yield 40000


def run_query(environ, reference, sql="select 1", *, approved=False, write=False, connection=None, store=None):
    connection = connection or FakeConnection([(1,)])
    result = remote_env.query(
        reference,
        sql,
        approved=approved,
        write=write,
        environ=environ,
        store=store if store is not None else FakeStore({reference: PASSWORD}),
        connect=connection,
        open_tunnel=fake_tunnel,
        status_reader=lambda: STATUS,
    )
    return result, connection


# --- descriptors ---


def test_parse_descriptor_reads_every_environment():
    environments, problems = remote_env.parse_descriptor("constelutions", DESCRIPTOR)

    assert problems == []
    assert [env.name for env in environments] == ["local", "qa", "production"]
    target = environments[2].targets["app"]
    assert isinstance(target, model.Target) and target.port == 5434


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({"tier": "staging"}, "tier must be one of"),
        ({"tier": "production"}, "needs a node and an ssh_user"),
        ({"tier": "local", "secret": "x"}, "unknown keys: secret"),
        ({"tier": "local", "targets": {"db": {"kind": "mysql"}}}, "kind must be one of"),
        ({"tier": "local", "targets": {"db": {"kind": "postgres", "port": 0}}}, "port must be"),
        ({"tier": "local", "targets": {"db": {"kind": "postgres", "port": 1}}}, "missing database, user"),
        (
            {"tier": "local", "targets": {"db": {"kind": "postgres", "port": 1, "database": "d", "user": "u"}}},
            "exactly one of host and container",
        ),
        (
            {
                "tier": "local",
                "targets": {
                    "db": {"kind": "postgres", "port": 1, "database": "d", "user": "u", "container": "x;rm -rf /"}
                },
            },
            "container must be a container name",
        ),
    ],
)
def test_parse_descriptor_reports_problems(environment, expected):
    _, problems = remote_env.parse_descriptor("constelutions", {"environments": {"env": environment}})

    assert any(expected in problem for problem in problems), problems


def test_parse_descriptor_rejects_an_ssh_user_that_looks_like_an_option():
    environment = {"tier": "production", "node": "box", "ssh_user": "-oProxyCommand=x"}

    _, problems = remote_env.parse_descriptor("constelutions", {"environments": {"env": environment}})

    assert "lowercase name" in problems[0]


def test_parse_descriptor_rejects_a_host_that_looks_like_an_option():
    target = {"kind": "postgres", "host": "-R9999", "port": 5432, "database": "app", "user": "ro"}
    environment = {"tier": "local", "targets": {"db": target}}

    _, problems = remote_env.parse_descriptor("constelutions", {"environments": {"env": environment}})

    assert "hostname or an IP address" in problems[0]


def test_parse_descriptor_rejects_a_bad_name():
    _, problems = remote_env.parse_descriptor("constelutions", {"environments": {"Prod": {"tier": "local"}}})

    assert "lowercase" in problems[0]


def test_world_without_environments_is_a_usage_error(environ):
    with pytest.raises(remote_env.UsageError, match="personal world has no remote environments"):
        remote_env.descriptor_path("personal", environ)


def test_resolve_names_the_known_targets(environ):
    with pytest.raises(remote_env.UsageError, match=r"known: app"):
        remote_env.resolve("constelutions/qa/missing", environ)


# --- tailscale ---


def test_find_node_matches_case_insensitively_and_takes_the_ipv4_address():
    node = remote_env.find_node(STATUS, "qa-box")

    assert node == remote_env.Node("qa-box", "100.64.0.3", online=False, ssh=False)


def test_find_node_reads_tailscale_ssh_from_host_keys():
    node = remote_env.find_node(STATUS, "prod-box")

    assert node is not None and node.ssh and node.address == "100.64.0.2"


def test_find_node_returns_none_for_an_unknown_name():
    assert remote_env.find_node(STATUS, "other") is None


def test_tunnel_command_never_asks_an_ssh_agent():
    node = remote_env.Node("prod-box", "100.64.0.2", True, True)
    target = remote_env.Target("app", "postgres", "127.0.0.1", 5434, "app", "ro")

    command = remote_env.tunnel_command(node, "operator", target, 40000)

    assert "IdentityAgent=none" in command
    assert "127.0.0.1:40000:127.0.0.1:5434" in command
    assert command[-1] == "operator@100.64.0.2"


# --- the tier gate ---


def test_production_without_approval_is_refused(environ):
    with pytest.raises(remote_env.RefusedError, match="pass --approved"):
        run_query(environ, "constelutions/production/app")


def test_production_write_is_refused_even_when_approved(environ):
    with pytest.raises(remote_env.RefusedError, match="writes are never allowed"):
        run_query(environ, "constelutions/production/app", approved=True, write=True)


def test_production_with_approval_runs_read_only_through_the_tunnel(environ):
    result, connection = run_query(environ, "constelutions/production/app", approved=True)

    assert result["rows"] == [{"value": 1}]
    assert result["read_only"] is True
    assert "default_transaction_read_only=on" in connection.kwargs["options"]
    assert connection.read_only is True
    assert connection.kwargs["port"] == 40000
    assert OPENED_TUNNELS[-1][0].address == "100.64.0.2"


def test_offline_node_is_reported(environ):
    with pytest.raises(remote_env.UsageError, match="offline"):
        run_query(environ, "constelutions/qa/app")


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM users",
        "drop table users",
        "with gone as (delete from users returning *) select * from gone",
        "truncate users",
        "alter table users add column x int",
    ],
)
def test_nonprod_destructive_write_is_refused(sql):
    qa = remote_env.Environment("edwire", "qa", "nonprod", "qa-box", "operator")

    with pytest.raises(remote_env.RefusedError, match="non-destructive"):
        remote_env.gate(qa, sql, approved=False, write=True)


def test_nonprod_keyword_inside_a_string_or_comment_is_allowed():
    qa = remote_env.Environment("edwire", "qa", "nonprod", "qa-box", "operator")
    sql = "insert into notes(text) values ('please delete me') -- drop later"

    assert remote_env.gate(qa, sql, approved=False, write=True) is False


def test_nonprod_without_write_is_read_only():
    qa = remote_env.Environment("edwire", "qa", "nonprod", "qa-box", "operator")

    assert remote_env.gate(qa, "update users set x = 1 where id = 2", approved=False, write=False) is True


def test_local_write_commits(environ):
    result, connection = run_query(environ, "constelutions/local/app", "insert into t values (1)", write=True)

    assert result["read_only"] is False
    assert connection.committed is True
    assert connection.kwargs["host"] == "localhost"


# --- secrets and masking ---


def test_missing_password_tells_the_user_how_to_set_it(environ):
    with pytest.raises(remote_env.UsageError, match="secret set constelutions/local/app"):
        run_query(environ, "constelutions/local/app", store=FakeStore())


def test_driver_error_is_masked(environ):
    connection = FakeConnection([], error=RuntimeError(f"auth failed for password {PASSWORD}"))

    with pytest.raises(remote_env.QueryError) as caught:
        run_query(environ, "constelutions/local/app", connection=connection)

    assert PASSWORD not in str(caught.value)
    assert "***" in str(caught.value)


def test_rows_are_masked(environ):
    result, _ = run_query(environ, "constelutions/local/app", connection=FakeConnection([(PASSWORD,)]))

    assert result["rows"] == [{"value": "***"}]


def test_rows_beyond_the_limit_are_truncated(environ):
    rows = [(index,) for index in range(model.MAX_ROWS + 5)]

    result, _ = run_query(environ, "constelutions/local/app", connection=FakeConnection(rows))

    assert result["row_count"] == model.MAX_ROWS
    assert result["truncated"] is True


def test_a_large_result_is_limited_and_says_how_to_narrow(environ):
    rows = [("x" * 1_000,) for _ in range(100)]

    result, _ = run_query(environ, "constelutions/local/app", connection=FakeConnection(rows))

    assert len(output.serialize(result)) < 30_000
    assert result["truncated"] is True and 0 < result["row_count"] < 100
    assert "select fewer columns" in result["hint"]


def test_an_error_that_quotes_a_huge_value_is_cut(environ):
    failing = FakeConnection([], error=ValueError("invalid input: " + "x" * 50_000))

    with pytest.raises(model.QueryError) as raised:
        run_query(environ, "constelutions/local/app", connection=failing)

    assert len(str(raised.value)) == output.MAX_ERROR_CHARS


def test_secret_status_never_prints_the_value(environ):
    store = FakeStore({"constelutions/qa/app": PASSWORD})

    line = remote_env.secret_command("status", "constelutions/qa/app", environ, store)

    assert line == "constelutions/qa/app: set"


def test_secret_set_needs_a_terminal(environ, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

    with pytest.raises(remote_env.UsageError, match="needs a terminal"):
        remote_env.secret_command("set", "constelutions/qa/app", environ, FakeStore())


def test_list_shows_whether_a_password_is_set_without_the_value(environ):
    store = FakeStore({"constelutions/production/app": PASSWORD})

    listed = remote_env.list_environments("constelutions", environ, store, STATUS)

    production = next(item for item in listed if item["reference"] == "constelutions/production")
    assert production["targets"]["app"]["password_set"] is True
    assert production["online"] is True
    assert PASSWORD not in json.dumps(listed)


def test_check_treats_a_world_without_a_descriptor_as_none(environ):
    healthy, lines = remote_env.check("edwire", environ, "fake store", has_store=True)

    assert any(line.startswith("none") and "edwire" in line for line in lines)
    assert not any("edwire" in line and line.startswith("needed") for line in lines)


def test_resolve_in_a_world_without_a_descriptor_is_a_usage_error(environ):
    with pytest.raises(remote_env.UsageError, match="edwire has no environments"):
        remote_env.resolve("edwire/qa/app", environ)


PRODUCTION = remote_env.Environment("constelutions", "production", "production", "prod-box", "operator")
QA = remote_env.Environment("edwire", "qa", "nonprod", "qa-box", "operator")


@pytest.mark.parametrize(
    "sql",
    [
        "commit; begin read write; insert into t values (1); commit",
        "select 1; select 2",
        "",
        "-- only a comment",
    ],
)
def test_anything_but_one_statement_is_refused(sql):
    with pytest.raises(remote_env.RefusedError, match="exactly one SQL statement"):
        remote_env.gate(PRODUCTION, sql, approved=True, write=False)


@pytest.mark.parametrize(
    "sql",
    [
        "select case when x > 1 then 'a; b' else 'c' end from t;",
        "select 1 -- trailing; comment",
        "select $$a;b$$",
    ],
)
def test_one_statement_with_semicolons_in_literals_or_comments_is_a_read(sql):
    assert remote_env.gate(PRODUCTION, sql, approved=True, write=False) is True


@pytest.mark.parametrize(
    "sql",
    [
        "DO $$ BEGIN DELETE FROM users; END $$",
        "call purge_users()",
        "execute purge_plan",
    ],
)
def test_nonprod_write_refuses_statements_that_hide_their_code(sql):
    with pytest.raises(remote_env.RefusedError, match="non-destructive"):
        remote_env.gate(QA, sql, approved=False, write=True)


def test_nonprod_upsert_with_on_conflict_do_is_allowed():
    sql = "insert into t(id) values (1) on conflict (id) do update set seen = now()"

    assert remote_env.gate(QA, sql, approved=False, write=True) is False


def test_nonprod_update_without_where_is_refused():
    with pytest.raises(remote_env.RefusedError, match="UPDATE without WHERE"):
        remote_env.gate(QA, "update users set active = false", approved=False, write=True)


def test_nonprod_update_with_where_is_allowed():
    assert remote_env.gate(QA, "update users set active = false where id = 7", approved=False, write=True) is False


def test_a_password_with_json_special_characters_is_masked(environ):
    password = 'pa"ss\\word'
    store = FakeStore({"constelutions/local/app": password})

    result, _ = run_query(environ, "constelutions/local/app", connection=FakeConnection([(password,)]), store=store)

    assert result["rows"] == [{"value": "***"}]
    assert password not in json.dumps(result)


def test_malformed_tailscale_json_is_a_usage_error(monkeypatch):
    monkeypatch.setattr(remote_env.shutil, "which", lambda _: "/usr/bin/tailscale")

    def runner(command, **kwargs):
        return remote_env.subprocess.CompletedProcess(command, 0, "not json", "")

    with pytest.raises(remote_env.UsageError, match="did not return JSON"):
        remote_env.tailscale_status(runner)


class ExitingSsh:
    """A Popen stand-in for an ssh that writes to stderr and exits before binding the port."""

    stderr_text = ""

    def __init__(self, command, *, stderr, **kwargs):
        self.command = command
        stderr.write(self.stderr_text)
        stderr.flush()
        self.terminated = False

    def poll(self):
        return 255

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 255


NODE = remote_env.Node("prod-box", "100.64.0.2", True, True)
TARGET = remote_env.Target("app", "postgres", "127.0.0.1", 5434, "app", "ro")


def test_tunnel_reports_the_sign_in_link_when_tailscale_asks_for_a_check(monkeypatch, tmp_path):
    monkeypatch.setattr(remote_env.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(ExitingSsh, "stderr_text", "# To authenticate, visit: https://login.tailscale.com/a/abc123\n")
    monkeypatch.setattr(remote_env.subprocess, "Popen", ExitingSsh)

    with pytest.raises(remote_env.UsageError, match=r"opens https://login\.tailscale\.com/a/abc123"):
        with remote_env.tunnel(NODE, "operator", TARGET):
            pass


def test_tunnel_reports_ssh_stderr_when_it_exits(monkeypatch, tmp_path):
    monkeypatch.setattr(remote_env.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(ExitingSsh, "stderr_text", "channel_setup_fwd_listener: cannot listen\n")
    monkeypatch.setattr(remote_env.subprocess, "Popen", ExitingSsh)

    with pytest.raises(remote_env.UsageError, match="closed: channel_setup_fwd_listener"):
        with remote_env.tunnel(NODE, "operator", TARGET):
            pass


def test_ssh_command_runs_a_remote_command_after_the_destination():
    command = remote_env.ssh_command(NODE, "operator", remote="hostname")

    assert command[-2:] == ["operator@100.64.0.2", "hostname"]
    assert "-N" not in command


def test_container_target_is_reached_at_its_current_address(environ):
    descriptor_path = Path(environ["CLAUDE_WORKSPACE_ROOT"]) / "Personal-Vault" / "Constelutions" / "environments.json"
    descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    descriptor["environments"]["production"]["targets"]["infra"] = {
        "kind": "postgres",
        "container": "pg-infra",
        "port": 5432,
        "database": "authentik",
        "user": "claude_ro",
    }
    descriptor_path.write_text(json.dumps(descriptor), encoding="utf-8")
    lookups: list[str] = []

    def address_reader(node, ssh_user, container):
        lookups.append(container)
        return "10.0.3.2"

    result = remote_env.query(
        "constelutions/production/infra",
        "select 1",
        approved=True,
        write=False,
        environ=environ,
        store=FakeStore({"constelutions/production/infra": PASSWORD}),
        connect=FakeConnection([(1,)]),
        open_tunnel=fake_tunnel,
        status_reader=lambda: STATUS,
        address_reader=address_reader,
    )

    assert lookups == ["pg-infra"]
    assert OPENED_TUNNELS[-1][2].host == "10.0.3.2"
    assert result["rows"] == [{"value": 1}]


def test_container_address_uses_docker_and_reads_the_first_address():
    calls: list[str] = []

    def runner(command, **kwargs):
        calls.append(command[-1])
        output = "docker\n" if command[-1] == remote_env.DOCKER_PROBE else "10.0.3.2 172.18.0.4 \n"
        return remote_env.subprocess.CompletedProcess(command, 0, output, "")

    address = remote_env.container_address(NODE, "operator", "pg-infra", runner)

    assert address == "10.0.3.2"
    assert calls[1].startswith("docker inspect --format") and calls[1].endswith("pg-infra")


def test_container_address_reports_a_stopped_container():
    def runner(command, **kwargs):
        output = "docker\n" if command[-1] == remote_env.DOCKER_PROBE else " \n"
        return remote_env.subprocess.CompletedProcess(command, 0, output, "")

    with pytest.raises(remote_env.UsageError, match="has no network address"):
        remote_env.container_address(NODE, "operator", "pg-infra", runner)


def query_local(environ, database, connection=None):
    return remote_env.query(
        "constelutions/local/app",
        "select 1",
        approved=False,
        write=False,
        environ=environ,
        store=FakeStore({"constelutions/local/app": PASSWORD}),
        connect=connection or FakeConnection([(1,)]),
        database=database,
    )


def test_query_can_pick_another_database_on_the_instance(environ):
    connection = FakeConnection([(1,)])

    result = query_local(environ, "glitchtip", connection)

    assert connection.kwargs["dbname"] == "glitchtip"
    assert result["database"] == "glitchtip"


def test_query_refuses_an_unsafe_database_name(environ):
    with pytest.raises(remote_env.UsageError, match="database"):
        query_local(environ, "x; drop")


@pytest.mark.parametrize(
    "sql",
    [
        "select '--'; commit; begin read write; insert into t values (1)",
        "select '/*'; delete from t; select '*/'",
        "select $$ a $$; delete from t",
        "select E'\\'--'; delete from t",
        'select 1 as "--"; delete from t',
    ],
)
def test_comment_markers_inside_literals_do_not_hide_a_second_statement(sql):
    environment = remote_env.Environment("c", "p", "production", "n", "u")

    with pytest.raises(remote_env.RefusedError, match="exactly one"):
        remote_env.gate(environment, sql, approved=True, write=False)


def test_a_delete_hidden_after_a_quoted_comment_marker_is_refused_in_nonprod():
    environment = remote_env.Environment("e", "qa", "nonprod", "n", "u")
    sql = "with a as (select '--' as c), d as (delete from users returning 1) select * from a, d"

    with pytest.raises(remote_env.RefusedError):
        remote_env.gate(environment, sql, approved=False, write=True)


@pytest.mark.parametrize(
    ("sql", "stripped"),
    [
        ("select 'a;b' -- c;d\n", "select ''  \n"),
        ("select /* a /* b */ ; */ 1", "select   1"),
        ("select $tag$ ; $tag$, 'it''s'", "select '', ''"),
    ],
)
def test_strip_sql_removes_comments_and_literals_in_order(sql, stripped):
    assert kind_postgres.strip_sql(sql) == stripped
