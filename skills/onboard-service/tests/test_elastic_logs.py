import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import onboard  # noqa: E402
import remote_env  # noqa: E402

URL = "https://logs.example.com:443"
STREAMS = ["acme-*-generic-default"]


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    return {"CLAUDE_WORKSPACE_ROOT": str(tmp_path)}


def add(environ, *, tier: str | None = "nonprod", apply=True, url=URL, reference="edwire/qa/logs") -> str:
    return onboard.onboard_logs(reference, url, STREAMS, tier, environ, apply=apply)


def test_the_plan_changes_nothing_and_prints_a_read_only_key(environ):
    shown = add(environ, apply=False)

    assert '"read"' in shown and '"cluster": []' in shown and "secret set edwire/qa/logs" in shown
    assert not remote_env.descriptor_path("edwire", environ).exists()


def test_apply_writes_a_target_the_runner_accepts(environ):
    add(environ)

    environment, target = remote_env.resolve("edwire/qa/logs", environ)
    assert environment.tier == "nonprod"
    assert isinstance(target, remote_env.LogTarget)


def test_replacing_a_log_target_is_shown_in_the_plan(environ):
    assert "REPLACES" not in add(environ)

    assert f"REPLACES the current target: {URL}" in add(environ, url="https://other.example.com", apply=False)


def test_a_database_target_is_never_replaced(environ):
    path = remote_env.descriptor_path("edwire", environ)
    path.parent.mkdir(parents=True)
    database = {"kind": "postgres", "host": "h", "port": 5432, "database": "d", "user": "u"}
    environment = {"tier": "nonprod", "node": "n", "ssh_user": "u", "targets": {"logs": database}}
    path.write_text(json.dumps({"environments": {"qa": environment}}), encoding="utf-8")

    with pytest.raises(remote_env.UsageError, match="already a postgres target"):
        add(environ)


def test_a_kibana_address_is_refused_with_the_right_one(environ):
    with pytest.raises(remote_env.UsageError, match=r"acme\.es\.example\.com"):
        add(environ, url="https://acme.kb.example.com")


def test_postgres_onboarding_says_when_an_environment_has_no_node(environ):
    add(environ)

    with pytest.raises(remote_env.UsageError, match="edwire/qa has no node"):
        onboard.connect("edwire/qa", environ, subprocess.run)


def test_a_second_environment_keeps_the_first(environ):
    add(environ)
    add(environ, tier="production", reference="edwire/production/logs")

    descriptor = json.loads(remote_env.descriptor_path("edwire", environ).read_text(encoding="utf-8"))
    assert list(descriptor["environments"]) == ["qa", "production"]


def test_a_new_environment_needs_a_tier_and_an_existing_one_keeps_its_own(environ):
    with pytest.raises(remote_env.UsageError, match="pass --tier"):
        add(environ, tier=None)
    add(environ)
    add(environ, tier=None)
    with pytest.raises(remote_env.UsageError, match="already nonprod"):
        add(environ, tier="local")


def test_a_bad_url_is_refused_before_anything_is_written(environ):
    with pytest.raises(remote_env.UsageError, match="https://"):
        add(environ, url="http://logs.example.com")

    assert not remote_env.descriptor_path("edwire", environ).exists()
