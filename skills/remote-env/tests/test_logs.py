import base64
import datetime as dt
import io
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import key_expiry  # noqa: E402
import kind_elasticsearch  # noqa: E402
import model  # noqa: E402
import output  # noqa: E402
import remote_env  # noqa: E402

NOW = dt.datetime(2026, 1, 31, 12, 0, tzinfo=dt.UTC)
KEY = base64.b64encode(b"key-id:key-secret").decode()
STREAMS = ["acme-*-generic-default", "logs-jobs-acme"]
READ = "FROM acme-*-generic-default | KEEP message"


def log_target(**changes) -> dict:
    return {"kind": "elasticsearch", "url": "https://logs.example.com:443", "streams": STREAMS} | changes


DESCRIPTOR = {
    "environments": {
        "qa": {"tier": "nonprod", "targets": {"logs": log_target()}},
        "production": {"tier": "production", "targets": {"logs": log_target()}},
    }
}


class FakeStore:
    name = "fake"

    def __init__(self, secrets: dict[str, str]) -> None:
        self.secrets = secrets

    def get(self, account: str) -> str | None:
        return self.secrets.get(account)

    def put(self, account: str, secret: str) -> None:
        self.secrets[account] = secret

    def delete(self, account: str) -> bool:
        return self.secrets.pop(account, None) is not None


class FakeClient:
    """Stands in for `Elasticsearch`: the class, the instance and its `esql` namespace."""

    def __init__(self, columns: list[str], values: list[list], error: Exception | None = None) -> None:
        self.columns, self.values, self.error = columns, values, error
        self.url = ""
        self.options: dict = {}
        self.request: dict = {}
        self.esql = self

    def __call__(self, url, **options):
        self.url, self.options = url, options
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def query(self, **request):
        self.request = request
        if self.error:
            raise self.error
        return {"columns": [{"name": name} for name in self.columns], "values": self.values, "is_partial": False}


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    folder = tmp_path / "Personal-Vault" / "EdWire"
    folder.mkdir(parents=True)
    (folder / "environments.json").write_text(json.dumps(DESCRIPTOR), encoding="utf-8")
    return {"CLAUDE_WORKSPACE_ROOT": str(tmp_path)}


def run_logs(environ, esql=READ, *, reference="edwire/qa/logs", client=None, approved=False, **options):
    client = client or FakeClient(["message"], [["hello"]])
    result = remote_env.query_logs(
        reference,
        esql,
        approved=approved,
        environ=environ,
        store=FakeStore({reference: KEY}),
        now=NOW,
        connect=client,
        **options,
    )
    return result, client


def gate(esql: str, streams: list[str] | None = None) -> None:
    target = model.LogTarget("logs", "elasticsearch", "https://logs.example.com", tuple(streams or STREAMS))
    kind_elasticsearch.gate(model.Environment("w", "qa", "nonprod", None, None), target, esql, approved=False)


# --- the descriptor ---


def test_an_environment_with_only_log_targets_needs_no_node():
    environments, problems = remote_env.parse_descriptor("edwire", DESCRIPTOR)

    assert problems == []
    assert environments[0].node is None


def test_a_database_target_still_needs_a_node():
    postgres = {"kind": "postgres", "host": "h", "port": 1, "database": "d", "user": "u"}
    raw = {"environments": {"qa": {"tier": "nonprod", "targets": {"logs": log_target(), "db": postgres}}}}

    _, problems = remote_env.parse_descriptor("edwire", raw)

    assert "needs a node" in problems[0]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"url": "http://logs.example.com"}, "must start with https://"),
        ({"url": "https://me:pw@logs.example.com"}, "no user, password"),
        ({"url": "https://logs.example.com:port"}, "not valid"),
        ({"url": None}, "missing url"),
        ({"streams": []}, "streams must list"),
        ({"streams": ["*"]}, "streams must list"),
        ({"streams": ["-acme"]}, "streams must list"),
        ({"api_key": "x"}, "unknown keys: api_key"),
    ],
)
def test_a_bad_log_target_is_reported(changes, expected):
    raw = {"environments": {"qa": {"tier": "nonprod", "targets": {"logs": log_target(**changes)}}}}

    _, problems = remote_env.parse_descriptor("edwire", raw)

    assert any(expected in problem for problem in problems), problems


# --- the gate ---


@pytest.mark.parametrize("nested", ["(FROM secrets | KEEP x)", "( /* c */ from logs-jobs-acme | KEEP x)"])
def test_a_nested_from_is_refused(nested):
    with pytest.raises(model.RefusedError, match="FROM inside"):
        gate(f"FROM logs-jobs-acme | WHERE x IN {nested}")


def test_the_word_from_in_a_string_is_not_a_nested_from():
    gate('FROM logs-jobs-acme | WHERE message LIKE "*(from cache)*"')


@pytest.mark.parametrize(
    "esql",
    [
        READ,
        "from acme-billing-*-generic-default, logs-jobs-acme metadata _id, _index | stats c = count(*) by _index",
        'FROM "logs-jobs-acme" | WHERE message LIKE "*a | enrich b*" | SORT @timestamp DESC',
        'FROM logs-jobs-acme | WHERE message == """say "hi" | drop""" | LIMIT 5',
        "FROM logs-jobs-acme // a comment | ENRICH x\n| LIMIT 5 /* | FORK */",
        "FROM logs-jobs-acme | KEEP `odd | name`",
    ],
)
def test_a_read_of_the_allowed_streams_passes(esql):
    gate(esql)


@pytest.mark.parametrize(
    "esql",
    [
        "FROM *",
        "FROM acme-*",
        "FROM acme-results-000001",
        "FROM logs-jobs-acme, acme-results-000001",
        "FROM logs-jobs-acme,-acme-x",
        "FROM other:logs-jobs-acme",
        "FROM logs-jobs-acme::failures",
        "FROM <logs-jobs-acme-{now/d}>",
        "FROM",
        "FROM logs-jobs-acme,",
        "",
        "SHOW INFO",
        "ROW a = 1",
        "FROM logs-jobs-acme | ENRICH people",
        "FROM logs-jobs-acme | LOOKUP JOIN acme-results ON id",
        "FROM logs-jobs-acme | COMPLETION message WITH model",
        "FROM logs-jobs-acme | FORK (WHERE a == 1) (WHERE a == 2)",
        "FROM logs-jobs-acme |",
        'FROM logs-jobs-acme | WHERE a == "unclosed | ENRICH x',
        "FROM logs-jobs-acme /* /* */ | ENRICH x */",
    ],
)
def test_anything_else_is_refused(esql):
    with pytest.raises(model.RefusedError):
        gate(esql)


def test_a_source_named_after_the_metadata_keyword_does_not_hide_the_next_source():
    with pytest.raises(model.RefusedError, match="'secret'"):
        gate("FROM logs-metadata,secret | LIMIT 1", ["logs-*"])


def test_production_without_approval_is_refused(environ):
    with pytest.raises(model.RefusedError, match="pass --approved"):
        run_logs(environ, reference="edwire/production/logs")


def test_production_with_approval_answers(environ):
    result, _ = run_logs(environ, reference="edwire/production/logs", approved=True)

    assert result["tier"] == "production"


# --- the window and the limits ---


def test_a_query_reads_the_last_hour_by_default(environ):
    result, client = run_logs(environ)

    assert client.request["filter"]["range"]["@timestamp"] == {
        "gte": "2026-01-31T11:00:00.000Z",
        "lte": "2026-01-31T12:00:00.000Z",
    }
    assert result["since"] == "2026-01-31T11:00:00.000Z"


@pytest.mark.parametrize(
    ("since", "expected"),
    [
        ("30m", "2026-01-31T11:30:00.000Z"),
        ("2d", "2026-01-29T12:00:00.000Z"),
        ("2026-01-31T05:00:00-06:00", "2026-01-31T11:00:00.000Z"),
        ("2026-01-31T09:00", "2026-01-31T09:00:00.000Z"),
    ],
)
def test_since_takes_a_span_or_a_time(environ, since, expected):
    result, _ = run_logs(environ, since=since)

    assert result["since"] == expected


@pytest.mark.parametrize("since", ["yesterday", "1w", "2026-02-01T00:00Z"])
def test_a_bad_or_empty_window_is_a_usage_error(environ, since):
    with pytest.raises(model.UsageError):
        run_logs(environ, since=since)


def test_the_limit_survives_a_trailing_comment(environ):
    _, client = run_logs(environ, f"{READ} // the end")

    assert client.request["query"].endswith("// the end\n| LIMIT 501")


def test_rows_beyond_the_limit_are_truncated(environ):
    client = FakeClient(["message"], [["x"]] * (model.MAX_ROWS + 1))

    result, _ = run_logs(environ, client=client)

    assert (result["row_count"], result["truncated"]) == (model.MAX_ROWS, True)


def test_long_values_are_shortened_and_empty_ones_dropped(environ):
    client = FakeClient(["message", "message.keyword", "user.name"], [["a" * 30, "a" * 30, None]])

    result, _ = run_logs(environ, client=client, cell_chars=10)

    assert result["rows"] == [{"message": "a" * 10 + "… [20 more characters]"}]


@pytest.mark.parametrize("export", [False, True])
def test_fields_named_like_a_secret_are_hidden(environ, export):
    columns = ["details.Raw.client_secret", "details.RefreshToken", "_source", "labels.Code", "token"]
    values = [["plain-1", ["plain-2"], {"http": {"Set-Cookie": "plain-3", "path": "/a"}}, "E42", 7]]

    result, _ = run_logs(environ, client=FakeClient(columns, values), export=export)

    text = Path(result["exported_to"]).read_text(encoding="utf-8") if export else output.serialize(result["rows"])
    assert "plain-" not in text
    assert "/a" in text and "E42" in text and '"token": 7' in text


def test_the_whole_output_is_limited_and_says_how_to_narrow(environ):
    columns = [f"field{index}" for index in range(20)]
    client = FakeClient(columns, [["\u2192" * 30] * 20] * 50)

    result, _ = run_logs(environ, client=client)

    assert len(output.serialize(result)) < 30_000
    assert result["truncated"] is True and 0 < result["row_count"] < 50
    assert "KEEP" in result["hint"]


def test_a_row_too_wide_to_print_is_not_mistaken_for_no_rows(environ):
    client = FakeClient([f"field{index}" for index in range(20)], [["x" * 1_900] * 20])

    result, _ = run_logs(environ, client=client)

    assert (result["row_count"], result["truncated"]) == (0, True)
    assert result["hint"].startswith("0 of the 1 rows")


def test_a_whole_document_is_shortened_too(environ):
    client = FakeClient(["_source"], [[{"error": {"stack_trace": ["a" * 30]}}]])

    result, _ = run_logs(environ, client=client, cell_chars=10)

    assert result["rows"][0]["_source"]["error"]["stack_trace"] == ["a" * 10 + "… [20 more characters]"]


def test_the_printed_result_fits_a_windows_pipe(environ, monkeypatch):
    monkeypatch.setenv("CLAUDE_WORKSPACE_ROOT", environ["CLAUDE_WORKSPACE_ROOT"])
    monkeypatch.setattr(remote_env.secret_store, "open_store", lambda: (FakeStore({"edwire/qa/logs": KEY}), "fake"))
    monkeypatch.setattr(kind_elasticsearch, "client_factory", lambda: FakeClient(["message"], [["sent \u2192 \u2705"]]))
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))

    code = remote_env.main(["logs", "edwire/qa/logs", "--esql", READ])
    sys.stdout.flush()

    assert code == 0
    assert json.loads(raw.getvalue())["rows"] == [{"message": "sent \u2192 \u2705"}]


@pytest.mark.parametrize("value", ["0", "-3", "many"])
def test_cell_chars_must_be_positive(value):
    with pytest.raises(SystemExit):
        remote_env.parse_arguments(["logs", "edwire/qa/logs", "--esql", READ, "--cell-chars", value])


# --- the key ---


def test_the_key_is_masked_in_rows_and_errors(environ):
    result, _ = run_logs(environ, client=FakeClient(["message"], [[f"used {KEY}"]]))
    assert result["rows"] == [{"message": "used ***"}]

    with pytest.raises(model.QueryError) as caught:
        run_logs(environ, client=FakeClient([], [], RuntimeError(f"bad key {KEY}")))
    assert KEY not in str(caught.value)


def test_a_missing_key_tells_the_user_how_to_set_it(environ):
    with pytest.raises(model.UsageError, match="secret set edwire/qa/logs"):
        remote_env.query_logs("edwire/qa/logs", READ, approved=False, environ=environ, store=FakeStore({}), now=NOW)


def test_secret_set_stores_an_encoded_key_and_refuses_anything_else(environ, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    store = FakeStore({})

    monkeypatch.setattr(remote_env.getpass, "getpass", lambda _: "id:secret")
    with pytest.raises(model.UsageError, match="not an encoded API key") as caught:
        remote_env.secret_command("set", "edwire/qa/logs", environ, store)
    assert "id:secret" not in str(caught.value) and store.secrets == {}

    monkeypatch.setattr(remote_env.getpass, "getpass", lambda _: f" {KEY}\n")
    monkeypatch.setattr("builtins.input", lambda _: "")
    remote_env.secret_command("set", "edwire/qa/logs", environ, store)
    assert store.secrets == {"edwire/qa/logs": KEY}


def set_key(environ, monkeypatch, store, typed: str, reference: str = "edwire/qa/logs") -> str:
    monkeypatch.setattr(remote_env.getpass, "getpass", lambda _: KEY)
    return remote_env.set_api_key(reference, environ, store, NOW.date(), lambda _: typed)


@pytest.mark.parametrize(("typed", "expected"), [("", None), ("2026-02-15", dt.date(2026, 2, 15))])
def test_storing_a_key_records_its_expiry(environ, monkeypatch, typed, expected):
    set_key(environ, monkeypatch, FakeStore({}), typed)

    assert key_expiry.read("edwire/qa/logs") == expected


def test_the_expiry_stays_on_this_machine_and_goes_with_the_key(environ, monkeypatch):
    descriptor = remote_env.descriptor_path("edwire", environ)
    before = descriptor.read_text(encoding="utf-8")
    store = FakeStore({})

    set_key(environ, monkeypatch, store, "2026-02-15")
    assert descriptor.read_text(encoding="utf-8") == before

    remote_env.secret_command("delete", "edwire/qa/logs", environ, store)
    assert key_expiry.read("edwire/qa/logs") is None


def test_a_production_key_needs_an_expiry(environ, monkeypatch):
    store = FakeStore({})

    with pytest.raises(model.UsageError, match="needs an expiry date"):
        set_key(environ, monkeypatch, store, "", reference="edwire/production/logs")

    assert store.secrets == {}


@pytest.mark.parametrize("typed", ["soon", "2026-01-31"])
def test_a_bad_expiry_stores_nothing_and_keeps_the_old_date(environ, monkeypatch, typed):
    store = FakeStore({})
    key_expiry.record("edwire/qa/logs", dt.date(2026, 3, 1))

    with pytest.raises(model.UsageError, match="nothing stored"):
        set_key(environ, monkeypatch, store, typed)

    assert store.secrets == {}
    assert key_expiry.read("edwire/qa/logs") == dt.date(2026, 3, 1)


@pytest.mark.parametrize(
    ("today", "healthy", "expected"),
    [
        (dt.date(2026, 1, 1), True, "expires on 2026-03-01"),
        (dt.date(2026, 2, 20), True, "in 9 days"),
        (dt.date(2026, 3, 2), False, "expired on 2026-03-01"),
    ],
)
def test_check_warns_about_the_key_expiry(environ, monkeypatch, today, healthy, expected):
    monkeypatch.setattr(remote_env, "tailscale_status", lambda: {"BackendState": "Running"})
    store = FakeStore({"edwire/qa/logs": KEY, "edwire/production/logs": KEY})
    key_expiry.record("edwire/qa/logs", dt.date(2026, 3, 1))

    result, lines = remote_env.check("edwire", environ, "fake", True, store, today)

    assert result is healthy
    assert any("edwire/qa/logs" in line and expected in line for line in lines), lines


def test_check_does_not_need_tailscale_for_log_targets(environ, monkeypatch):
    def offline():
        raise model.UsageError("tailscale is not installed on this machine")

    monkeypatch.setattr(remote_env, "tailscale_status", offline)
    store = FakeStore({"edwire/qa/logs": KEY, "edwire/production/logs": KEY})

    healthy, lines = remote_env.check("edwire", environ, "fake", True, store, dt.date(2026, 1, 1))

    assert healthy and lines[0].startswith("unused")


def test_list_shows_the_streams_and_never_the_key(environ):
    listed = remote_env.list_environments("edwire", environ, FakeStore({"edwire/qa/logs": KEY}), None)

    assert listed[0]["targets"]["logs"]["streams"] == STREAMS
    assert listed[0]["targets"]["logs"]["key_set"] is True
    assert KEY not in json.dumps(listed)


def test_sql_and_logs_are_not_interchangeable(environ):
    with pytest.raises(model.UsageError, match="holds logs"):
        remote_env.query("edwire/qa/logs", "select 1", approved=False, write=False, environ=environ, store=None)


# --- exports ---


def test_an_export_lands_in_dumps_as_one_json_object_per_line(environ, tmp_path):
    client = FakeClient(["@timestamp", "message"], [["2026-01-31T11:30:00Z", "ñandú"], ["2026-01-31T11:31:00Z", None]])

    result, _ = run_logs(environ, client=client, export=True)

    path = Path(result["exported_to"])
    assert path.parent == tmp_path / "dumps" / "remote-env"
    assert [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] == [
        {"@timestamp": "2026-01-31T11:30:00Z", "message": "ñandú"},
        {"@timestamp": "2026-01-31T11:31:00Z"},
    ]


def test_production_is_exported_only_when_approved(environ, tmp_path):
    with pytest.raises(model.RefusedError, match="pass --approved"):
        run_logs(environ, reference="edwire/production/logs", export=True)
    assert not (tmp_path / "dumps").exists()

    result, _ = run_logs(environ, reference="edwire/production/logs", approved=True, export=True)

    assert Path(result["exported_to"]).name.startswith("edwire-production-logs-")


def test_an_export_without_rows_writes_no_file(environ, tmp_path):
    result, _ = run_logs(environ, client=FakeClient(["message"], []), export=True)

    assert result["exported_to"] is None
    assert not (tmp_path / "dumps").exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps permissions in ACLs, not in the mode")
def test_only_the_owner_can_read_an_export(environ):
    result, _ = run_logs(environ, export=True)

    path = Path(result["exported_to"])
    assert (path.stat().st_mode & 0o777, path.parent.stat().st_mode & 0o777) == (0o600, 0o700)


def test_check_reports_the_exports_left_on_disk(environ, monkeypatch):
    monkeypatch.setattr(remote_env, "tailscale_status", lambda: {"BackendState": "Running"})
    result, _ = run_logs(environ, export=True)

    _, lines = remote_env.check("edwire", environ, "fake", True, FakeStore({}))

    assert lines[-1].startswith("cleanup") and Path(result["exported_to"]).name in lines[-1]


def test_delete_reaches_only_its_own_exports(environ, tmp_path):
    result, _ = run_logs(environ, export=True)
    mine = tmp_path / "dumps" / "mine.jsonl"
    mine.write_text("{}", encoding="utf-8")

    for name in ("../mine.jsonl", str(mine), "mine.jsonl", "*"):
        with pytest.raises(model.UsageError, match="no export named"):
            remote_env.exports_command("delete", name, tmp_path)
    remote_env.exports_command("delete", Path(result["exported_to"]).name, tmp_path)

    assert mine.exists()
    assert remote_env.exports_command("list", None, tmp_path) == "no exports on disk"
