import base64
import hashlib
import hmac
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import postgres  # noqa: E402


def test_scram_verifier_matches_its_keys():
    salt = b"0123456789abcdef"

    verifier = postgres.scram_verifier("pencil", salt)

    head, keys = verifier.split("$", 1)[1].split("$")
    iterations, salt_b64 = head.split(":")
    stored_b64, server_b64 = keys.split(":")
    salted = hashlib.pbkdf2_hmac("sha256", b"pencil", salt, 4096)
    assert verifier.startswith("SCRAM-SHA-256$4096:")
    assert base64.b64decode(salt_b64) == salt
    assert base64.b64decode(stored_b64) == hashlib.sha256(hmac.digest(salted, b"Client Key", "sha256")).digest()
    assert base64.b64decode(server_b64) == hmac.digest(salted, b"Server Key", "sha256")
    assert iterations == "4096"


def test_scram_verifier_salts_each_call():
    assert postgres.scram_verifier("same") != postgres.scram_verifier("same")


def test_new_password_is_long_and_ascii():
    password = postgres.new_password()

    assert len(password) >= 40
    assert password.isascii()


def test_provisioning_sql_holds_the_verifier_not_the_password():
    password = "plain-text-password"
    verifier = postgres.scram_verifier(password)

    sql = postgres.provisioning_sql("claude_ro", verifier)

    assert password not in sql
    assert f"PASSWORD '{verifier}'" in sql


def test_provisioning_sql_grants_read_all_data_and_nothing_that_writes():
    sql = postgres.provisioning_sql("claude_ro", "v")

    assert 'GRANT pg_read_all_data TO "claude_ro";' in sql
    assert "default_transaction_read_only = on" in sql
    assert "NOSUPERUSER" in sql and "NOBYPASSRLS" in sql
    assert "pg_write_all_data" not in sql
    assert sql.splitlines()[0].endswith("\\gexec")


def test_redact_hides_the_verifier():
    verifier = postgres.scram_verifier("x")
    sql = postgres.provisioning_sql("claude_ro", verifier)

    assert verifier not in postgres.redact(sql, verifier)


@pytest.mark.parametrize("role", ["Claude", "ro; drop role x", "-ro", ""])
def test_provisioning_sql_refuses_unsafe_role_names(role):
    with pytest.raises(postgres.ProvisionError):
        postgres.provisioning_sql(role, "v")


def test_endpoint_prefers_a_loopback_port():
    ports = {"5432/tcp": [{"HostIp": "0.0.0.0", "HostPort": "5433"}, {"HostIp": "127.0.0.1", "HostPort": "5434"}]}

    endpoint = postgres.choose_endpoint(ports, ["10.0.1.4"], "pg")

    assert (endpoint.host, endpoint.port, endpoint.exposed) == ("127.0.0.1", 5434, False)


def test_endpoint_flags_a_port_published_on_every_interface():
    endpoint = postgres.choose_endpoint({"5432/tcp": [{"HostIp": "0.0.0.0", "HostPort": "5433"}]}, [], "pg")

    assert endpoint.exposed is True
    assert endpoint.port == 5433


def test_endpoint_without_a_published_port_keeps_the_container_name():
    endpoint = postgres.choose_endpoint({"5432/tcp": None}, ["", "10.0.1.4"], "pg-infra")

    assert (endpoint.container, endpoint.port) == ("pg-infra", 5432)
    assert endpoint.shown == "container pg-infra:5432"
    assert postgres.target_entry(endpoint, "app", "claude_ro") == {
        "kind": "postgres",
        "container": "pg-infra",
        "port": 5432,
        "database": "app",
        "user": "claude_ro",
    }


def test_endpoint_without_any_address_is_an_error():
    with pytest.raises(postgres.ProvisionError):
        postgres.choose_endpoint(None, [], "pg")


def test_add_target_is_idempotent_and_refuses_a_conflict():
    descriptor = {"environments": {"production": {"tier": "production"}}}
    entry = {"kind": "postgres", "host": "127.0.0.1", "port": 5434, "database": "app", "user": "claude_ro"}

    postgres.add_target(descriptor, "production", "app", entry)
    postgres.add_target(descriptor, "production", "app", entry)

    assert descriptor["environments"]["production"]["targets"] == {"app": entry}
    with pytest.raises(postgres.ProvisionError, match="already exists"):
        postgres.add_target(descriptor, "production", "app", entry | {"port": 1})
