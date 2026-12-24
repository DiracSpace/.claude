import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import sdlc_bridge  # noqa: E402
from model import Environment, LogTarget, UsageError  # noqa: E402

LOGS = LogTarget("logs", "elasticsearch", "https://logs.example.com", ("acme-*",))
ENVIRONMENTS = [
    Environment("edwire", "qa", "nonprod", None, None, {"logs": LOGS}),
    Environment("edwire", "production", "production", None, None, {"logs": LOGS}),
]


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    return {"SDLC_CONNECTIONS_HOME": str(tmp_path / ".connections")}


def test_each_target_becomes_a_connection_that_holds_only_its_reference(environ, tmp_path):
    sdlc_bridge.write(sdlc_bridge.plan(ENVIRONMENTS, environ))

    connection = json.loads((tmp_path / ".connections" / "edwire-qa-logs" / "connection.json").read_text("utf-8"))
    production = json.loads(
        (tmp_path / ".connections" / "edwire-production-logs" / "connection.json").read_text("utf-8")
    )
    assert connection["public"] == {"REMOTE_ENV_REFERENCE": "edwire/qa/logs"}
    assert (connection["production"], production["production"]) == (False, True)
    assert not list(tmp_path.rglob(".env"))


def test_environments_share_one_surface(environ, tmp_path):
    files = sdlc_bridge.plan(ENVIRONMENTS, environ)

    assert len([file for file in files if file.path.name == "surface.json"]) == 1


def test_two_targets_with_one_connection_name_are_refused(environ):
    clashing = [
        Environment("edwire", "production", "production", None, None, {"usc-logs": LOGS}),
        Environment("edwire", "production-usc", "production", None, None, {"logs": LOGS}),
    ]
    named = [replace(env, targets={name: replace(LOGS, name=name) for name in env.targets}) for env in clashing]

    with pytest.raises(UsageError, match="rename one"):
        sdlc_bridge.plan(named, environ)


def test_a_second_run_changes_nothing(environ):
    sdlc_bridge.write(sdlc_bridge.plan(ENVIRONMENTS, environ))

    assert {file.action for file in sdlc_bridge.plan(ENVIRONMENTS, environ)} == {"unchanged"}


def test_the_users_own_connection_and_surface_are_left_alone(environ, tmp_path):
    connection = tmp_path / ".connections" / "edwire-qa-logs" / "connection.json"
    surface = tmp_path / ".surfaces" / "edwire-logs" / "surface.json"
    for path in (connection, surface):
        path.parent.mkdir(parents=True)
        path.write_text('{"mine": true}', encoding="utf-8")

    sdlc_bridge.write(sdlc_bridge.plan(ENVIRONMENTS, environ))

    assert connection.read_text("utf-8") == surface.read_text("utf-8") == '{"mine": true}'
