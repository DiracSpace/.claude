import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gbm_http  # noqa: E402
import gbm_session  # noqa: E402
from gbm_http import Secret, SessionMissingError, SessionRefusedError, UsageError  # noqa: E402
from gbm_session import FileVault, SecretServiceVault, Session, VaultChoice  # noqa: E402

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
ACCESS = "access-token-value-1"
REFRESH = "refresh-token-value-1"


def make_session(*, obtained_at: datetime = NOW, refresh: str | None = REFRESH) -> Session:
    return Session(
        access_token=Secret(ACCESS),
        refresh_token=Secret(refresh) if refresh else None,
        obtained_at=obtained_at,
        expires_in=3600,
        latitude=19.4,
        longitude=-99.1,
    )


def completed(code: int, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=code, stdout=out, stderr=err)


def test_session_roundtrips_and_never_prints_a_token() -> None:
    session = make_session()

    loaded = Session.from_json(session.to_json())

    assert loaded.access_token.reveal() == ACCESS
    assert loaded.refresh_token is not None and loaded.refresh_token.reveal() == REFRESH
    assert loaded.obtained_at == NOW
    assert ACCESS not in repr(loaded)
    assert REFRESH not in str(loaded)


def test_session_holds_no_email_or_password_field() -> None:
    assert set(json.loads(make_session().to_json())) == {
        "access_token",
        "refresh_token",
        "obtained_at",
        "expires_in",
        "latitude",
        "longitude",
        "client_id",
    }


@pytest.mark.parametrize(
    ("age_minutes", "state", "left"),
    [(0, "valid", 10), (4, "valid", 6), (9.5, "valid", 0), (10, "expired", 0), (45, "expired", 0)],
)
def test_an_access_token_is_trusted_for_ten_minutes(age_minutes: float, state: str, left: int) -> None:
    session = make_session(obtained_at=NOW - timedelta(minutes=age_minutes))

    assert session.state(NOW) == state
    assert session.minutes_left(NOW) == left


def test_a_damaged_session_text_says_to_log_in_again() -> None:
    with pytest.raises(UsageError, match="run the login again"):
        Session.from_json("{not json")


def test_file_vault_saves_whole_and_loads_back(tmp_path: Path) -> None:
    vault = FileVault(tmp_path / ".credentials" / "gbm-session.json")

    assert vault.load() is None
    vault.save(make_session())

    assert vault.load() is not None
    assert [item.name for item in vault.path.parent.iterdir()] == ["gbm-session.json"]
    if sys.platform != "win32":
        assert vault.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI")
def test_dpapi_vault_encrypts_on_disk_and_decrypts_back(tmp_path: Path) -> None:
    vault = gbm_session.DpapiVault(tmp_path / "gbm-session.bin")

    vault.save(make_session())

    raw = vault.path.read_bytes()
    assert ACCESS.encode() not in raw
    assert REFRESH.encode() not in raw
    loaded = vault.load()
    assert loaded is not None and loaded.access_token.reveal() == ACCESS


def test_secret_service_vault_passes_the_secret_on_stdin_never_in_the_arguments() -> None:
    calls: list[tuple[list[str], dict]] = []

    def runner(args: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        calls.append((args, kwargs))
        return completed(0, out=make_session().to_json())

    vault = SecretServiceVault(runner)
    vault.save(make_session())
    loaded = vault.load()

    store_args, store_kwargs = calls[0]
    assert store_args[:2] == ["secret-tool", "store"]
    assert all(ACCESS not in argument and REFRESH not in argument for argument in store_args)
    assert ACCESS in store_kwargs["input"]
    assert loaded is not None


def test_secret_service_load_returns_none_when_nothing_is_stored() -> None:
    assert SecretServiceVault(lambda args, **kwargs: completed(1)).load() is None


def test_secret_service_save_reports_a_keyring_that_refuses() -> None:
    with pytest.raises(UsageError, match="keyring refused"):
        SecretServiceVault(lambda args, **kwargs: completed(1, err="locked")).save(make_session())


@pytest.mark.parametrize(
    ("which", "runner_result", "expected"),
    [
        (None, None, "missing"),
        ("/usr/bin/secret-tool", completed(1), "ready"),
        ("/usr/bin/secret-tool", completed(1, err="Cannot autolaunch D-Bus"), "no_service"),
        ("/usr/bin/secret-tool", completed(2, err="boom"), "no_service"),
    ],
)
def test_probe_secret_tool_states(which: str | None, runner_result, expected: str) -> None:
    result = gbm_session.probe_secret_tool(lambda name: which, lambda args, **kwargs: runner_result)

    assert result == expected


def test_open_vault_on_windows_uses_dpapi(tmp_path: Path) -> None:
    choice = gbm_session.open_vault(system="Windows", directory=tmp_path)

    assert choice.vault is not None and choice.vault.name == "dpapi"
    assert choice.secret_tool == "not_applicable"


def test_open_vault_on_linux_uses_the_keyring_when_it_works(tmp_path: Path) -> None:
    choice = gbm_session.open_vault(
        system="Linux",
        which=lambda name: "/usr/bin/secret-tool",
        runner=lambda a, **k: completed(1),
        directory=tmp_path,
    )

    assert choice.vault is not None and choice.vault.name == "secret_service"
    assert choice.secret_tool == "ready"


def test_open_vault_on_linux_without_the_tool_gives_no_vault_until_the_user_agrees(tmp_path: Path) -> None:
    choice = gbm_session.open_vault(system="Linux", which=lambda name: None, directory=tmp_path)

    assert choice.vault is None
    assert choice.secret_tool == "missing"
    agreed = gbm_session.open_vault(system="Linux", which=lambda name: None, directory=tmp_path, allow_file=True)
    assert agreed.vault is not None and agreed.vault.name == "file"


def test_open_vault_on_another_system_never_uses_a_plain_file_without_consent(tmp_path: Path) -> None:
    choice = gbm_session.open_vault(system="Darwin", directory=tmp_path)

    assert choice.vault is None
    assert choice.secret_tool == "not_applicable"
    agreed = gbm_session.open_vault(system="Darwin", directory=tmp_path, allow_file=True)
    assert agreed.vault is not None and agreed.vault.name == "file"


def test_open_vault_on_linux_keeps_using_a_file_that_already_exists(tmp_path: Path) -> None:
    FileVault(tmp_path / "gbm-session.json").save(make_session())

    choice = gbm_session.open_vault(system="Linux", which=lambda name: None, directory=tmp_path)

    assert choice.vault is not None and choice.vault.name == "file"


@pytest.mark.parametrize(
    ("release", "expected"),
    [
        ("ID=ubuntu\nID_LIKE=debian\n", "sudo apt install libsecret-tools"),
        ('ID="fedora"\n', "sudo dnf install libsecret"),
        ("ID=endeavouros\nID_LIKE=arch\n", "sudo pacman -S libsecret"),
        ("ID=nixos\n", "install the package that provides `secret-tool`"),
        ("", "install the package that provides `secret-tool`"),
    ],
)
def test_install_command_follows_the_system(release: str, expected: str) -> None:
    assert gbm_session.install_command(release).startswith(expected)


def test_parse_env_file_reads_pairs_comments_and_quotes() -> None:
    text = "# comment\nGBM_EMAIL=\"jane@example.com\"\nexport GBM_DEVICE_LATITUDE=19.4\n\nbroken line\nX='a b'\n"

    assert gbm_session.parse_env_file(text) == {
        "GBM_EMAIL": "jane@example.com",
        "GBM_DEVICE_LATITUDE": "19.4",
        "X": "a b",
    }


def test_config_prefers_the_environment_over_the_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "GBM_EMAIL=file@example.com\nGBM_DEVICE_LATITUDE=10\nGBM_DEVICE_LONGITUDE=20\n", encoding="utf-8"
    )

    config = gbm_session.load_config({"GBM_EMAIL": "env@example.com"}, env_file)

    assert config.email is not None and config.email.reveal() == "env@example.com"
    assert config.email_source == "environment"
    assert (config.latitude, config.longitude) == (10.0, 20.0)


def test_config_reports_where_the_email_came_from_and_never_shows_it(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("GBM_EMAIL=file@example.com\n", encoding="utf-8")

    from_file = gbm_session.load_config({}, env_file)
    nothing = gbm_session.load_config({}, tmp_path / "missing.env")

    assert from_file.email_source == "file"
    assert "file@example.com" not in repr(from_file)
    assert nothing.email is None and nothing.email_source == "prompt"


@pytest.mark.parametrize(
    ("name", "value"),
    [("GBM_DEVICE_LATITUDE", "north"), ("GBM_DEVICE_LATITUDE", "91"), ("GBM_DEVICE_LONGITUDE", "-181")],
)
def test_config_rejects_a_bad_coordinate_and_names_the_variable(tmp_path: Path, name: str, value: str) -> None:
    with pytest.raises(UsageError, match=name):
        gbm_session.load_config({name: value}, tmp_path / ".env")


def test_require_session_says_what_to_do_when_there_is_none(tmp_path: Path) -> None:
    with pytest.raises(SessionMissingError, match="run the login"):
        gbm_session.require_session(VaultChoice(FileVault(tmp_path / "none.json"), "not_applicable"))
    with pytest.raises(SessionMissingError, match="secret-tool: missing"):
        gbm_session.require_session(VaultChoice(None, "missing"))


def refresh_handler(seen: list[httpx.Request], *, rotate: bool = True, status: int = 200):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if status != 200:
            return httpx.Response(status, json={"id": "NotAuthorizedException"})
        body = {"accessToken": "new-access-token", "expiresIn": 3600, "tokenType": "Bearer"}
        if rotate:
            body["refreshToken"] = "new-refresh-token"
        return httpx.Response(200, json=body)

    return handler


def test_refresh_sends_pascal_case_and_keeps_the_rotated_refresh_token() -> None:
    seen: list[httpx.Request] = []

    renewed = gbm_session.refresh_session(
        make_session(), transport=httpx.MockTransport(refresh_handler(seen)), now=NOW + timedelta(minutes=30)
    )

    assert json.loads(seen[0].content) == {"ClientId": gbm_http.CLIENT_ID, "RefreshToken": REFRESH}
    assert str(seen[0].url) == gbm_http.REFRESH_URL
    assert renewed.access_token.reveal() == "new-access-token"
    assert renewed.refresh_token is not None and renewed.refresh_token.reveal() == "new-refresh-token"
    assert renewed.obtained_at == NOW + timedelta(minutes=30)


def test_refresh_keeps_the_old_refresh_token_when_none_is_sent() -> None:
    renewed = gbm_session.refresh_session(
        make_session(), transport=httpx.MockTransport(refresh_handler([], rotate=False)), now=NOW
    )

    assert renewed.refresh_token is not None and renewed.refresh_token.reveal() == REFRESH


def test_refresh_without_a_refresh_token_or_when_refused() -> None:
    with pytest.raises(SessionRefusedError, match="no refresh token"):
        gbm_session.refresh_session(make_session(refresh=None), now=NOW)
    with pytest.raises(SessionRefusedError):
        gbm_session.refresh_session(
            make_session(), transport=httpx.MockTransport(refresh_handler([], status=422)), now=NOW
        )


def test_fresh_session_renews_only_an_old_token_and_saves_the_new_one(tmp_path: Path) -> None:
    vault = FileVault(tmp_path / "session.json")
    vault.save(make_session(obtained_at=NOW - timedelta(minutes=30)))
    seen: list[httpx.Request] = []
    choice = VaultChoice(vault, "not_applicable")

    renewed = gbm_session.fresh_session(choice, transport=httpx.MockTransport(refresh_handler(seen)), now=NOW)
    again = gbm_session.fresh_session(choice, transport=httpx.MockTransport(refresh_handler(seen)), now=NOW)

    assert renewed.access_token.reveal() == "new-access-token"
    assert again.access_token.reveal() == "new-access-token"
    assert len(seen) == 1


def test_status_reports_the_state_the_store_and_where_the_email_comes_from(tmp_path: Path, capsys) -> None:
    vault = FileVault(tmp_path / "session.json")
    vault.save(make_session(obtained_at=NOW - timedelta(minutes=3)))

    code = gbm_session.main(
        ["status"],
        environ={"GBM_EMAIL": "jane@example.com"},
        choice=VaultChoice(vault, "not_applicable"),
        now=NOW,
        env_file=tmp_path / ".env",
    )

    printed = capsys.readouterr().out
    result = json.loads(printed)
    assert code == 0
    assert result["state"] == "valid"
    assert result["minutes_left"] == 7
    assert result["store"] == "file"
    assert result["email_source"] == "environment"
    assert result["refreshable"] is True
    for leaked in (ACCESS, REFRESH, "jane@example.com"):
        assert leaked not in printed


def test_status_with_no_session_and_no_vault(tmp_path: Path, capsys) -> None:
    code = gbm_session.main(
        ["status"], environ={}, choice=VaultChoice(None, "missing"), now=NOW, env_file=tmp_path / ".env"
    )

    result = json.loads(capsys.readouterr().out)
    assert code == 0
    assert (result["state"], result["store"], result["secret_tool"]) == ("missing", "none", "missing")


def test_refresh_command_saves_the_new_session_and_prints_no_token(tmp_path: Path, capsys) -> None:
    vault = FileVault(tmp_path / "session.json")
    vault.save(make_session(obtained_at=NOW - timedelta(minutes=30)))

    code = gbm_session.main(
        ["refresh"],
        environ={},
        choice=VaultChoice(vault, "not_applicable"),
        transport=httpx.MockTransport(refresh_handler([])),
        now=NOW,
        env_file=tmp_path / ".env",
    )

    printed = capsys.readouterr().out
    assert code == 0
    assert "new-access-token" not in printed
    loaded = vault.load()
    assert loaded is not None and loaded.access_token.reveal() == "new-access-token"


def test_refresh_command_exit_codes(tmp_path: Path, capsys) -> None:
    vault = FileVault(tmp_path / "session.json")
    vault.save(make_session())
    choice = VaultChoice(vault, "not_applicable")
    kwargs: dict[str, Any] = {"environ": {}, "choice": choice, "now": NOW, "env_file": tmp_path / ".env"}

    refused = gbm_session.main(["refresh"], transport=httpx.MockTransport(refresh_handler([], status=422)), **kwargs)
    failed = gbm_session.main(["refresh"], transport=httpx.MockTransport(lambda request: httpx.Response(500)), **kwargs)
    missing = gbm_session.main(
        ["refresh"],
        environ={},
        choice=VaultChoice(FileVault(tmp_path / "none.json"), "not_applicable"),
        now=NOW,
        env_file=tmp_path / ".env",
    )

    assert (refused, failed, missing) == (3, 5, 2)
    capsys.readouterr()
