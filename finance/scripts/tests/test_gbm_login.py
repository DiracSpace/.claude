import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gbm_http  # noqa: E402
import gbm_login  # noqa: E402
import gbm_session  # noqa: E402
from gbm_http import Secret, UsageError  # noqa: E402
from gbm_login import Prompts  # noqa: E402
from gbm_session import Config, FileVault, VaultChoice  # noqa: E402

NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
PASSWORD = "correct horse battery"
CODE = "123456"
EMAIL = "jane@example.com"


class Script:
    """Answers the prompts from fixed lists and records what was asked and said."""

    def __init__(self, asked: list[str] | None = None, secret: list[str] | None = None) -> None:
        self.asked: list[str] = list(asked or [])
        self.secret: list[str] = list(secret or [])
        self.questions: list[str] = []
        self.said: list[str] = []

    def prompts(self) -> Prompts:
        def ask(question: str) -> str:
            self.questions.append(question)
            return self.asked.pop(0)

        def ask_secret(question: str) -> str:
            self.questions.append(question)
            return self.secret.pop(0)

        return Prompts(ask=ask, ask_secret=ask_secret, say=self.said.append)


def config(*, email: str | None = EMAIL, latitude: float | None = 19.4, longitude: float | None = -99.1) -> Config:
    return Config(Secret(email) if email else None, latitude, longitude, "environment" if email else "prompt")


def mfa_handler(seen: list[httpx.Request], *, challenge_status: int = 200):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if str(request.url) == gbm_http.LOGIN_URL:
            return httpx.Response(
                200,
                json={
                    "challengeInfo": {
                        "challengeType": "SOFTWARE_TOKEN_MFA",
                        "session": "temp-session-1",
                        "user": "user-1",
                    },
                    "id": "ChallengeRequired",
                },
            )
        if challenge_status != 200:
            return httpx.Response(challenge_status, json={"id": "CodeMismatchException"})
        return httpx.Response(
            200, json={"accessToken": "login-access-token", "refreshToken": "login-refresh-token", "expiresIn": 3600}
        )

    return handler


def test_login_with_a_code_saves_the_session_and_sends_the_documented_bodies(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    vault = FileVault(tmp_path / "session.json")
    script = Script(secret=[PASSWORD, CODE])

    session = gbm_login.run_login(
        config(),
        VaultChoice(vault, "not_applicable"),
        script.prompts(),
        transport=httpx.MockTransport(mfa_handler(seen)),
        now=NOW,
    )

    login_body = json.loads(seen[0].content)
    challenge_body = json.loads(seen[1].content)
    assert login_body == {"clientid": gbm_http.CLIENT_ID, "user": EMAIL, "password": PASSWORD}
    assert challenge_body == {
        "clientid": gbm_http.CLIENT_ID,
        "user": "user-1",
        "session": "temp-session-1",
        "code": CODE,
        "challengeType": "SOFTWARE_TOKEN_MFA",
    }
    assert seen[0].headers["device-latitude"] == "19.4"
    assert session.access_token.reveal() == "login-access-token"
    saved = vault.load()
    assert saved is not None and saved.refresh_token is not None
    assert PASSWORD not in vault.path.read_text(encoding="utf-8")
    assert EMAIL not in vault.path.read_text(encoding="utf-8")


def test_login_without_two_step_verification_needs_no_code(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"accessToken": "a", "refreshToken": "r", "expiresIn": 3600})

    script = Script(secret=[PASSWORD])
    session = gbm_login.run_login(
        config(),
        VaultChoice(FileVault(tmp_path / "s.json"), "x"),
        script.prompts(),
        transport=httpx.MockTransport(handler),
        now=NOW,
    )

    assert session.access_token.reveal() == "a"
    assert len(script.questions) == 1


def test_missing_email_and_coordinates_are_asked_and_present_ones_are_not(tmp_path: Path) -> None:
    script = Script(asked=[EMAIL, "19.4", "-99.1"], secret=[PASSWORD, CODE])

    gbm_login.run_login(
        config(email=None, latitude=None, longitude=None),
        VaultChoice(FileVault(tmp_path / "s.json"), "x"),
        script.prompts(),
        transport=httpx.MockTransport(mfa_handler([])),
        now=NOW,
    )
    assert [question.split(" ")[0] for question in script.questions[:3]] == ["GBM+", "Approximate", "Approximate"]

    quiet = Script(secret=[PASSWORD, CODE])
    gbm_login.run_login(
        config(),
        VaultChoice(FileVault(tmp_path / "t.json"), "x"),
        quiet.prompts(),
        transport=httpx.MockTransport(mfa_handler([])),
        now=NOW,
    )
    assert len(quiet.questions) == 2


@pytest.mark.parametrize("code", ["12345", "abcdef", ""])
def test_a_code_that_is_not_six_digits_is_refused_before_any_request(code: str, tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    script = Script(secret=[PASSWORD, code])

    with pytest.raises(UsageError, match="six digits"):
        gbm_login.run_login(
            config(),
            VaultChoice(FileVault(tmp_path / "s.json"), "x"),
            script.prompts(),
            transport=httpx.MockTransport(mfa_handler(seen)),
            now=NOW,
        )

    assert len(seen) == 1  # only the first login request went out


def test_a_refused_login_exits_3_prints_no_secret_and_is_not_retried(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(422, json={"id": "NotAuthorizedException", "message": f"bad {PASSWORD} for {EMAIL}"})

    script = Script(secret=[PASSWORD])
    code = gbm_login.main(
        environ={"GBM_EMAIL": EMAIL, "GBM_DEVICE_LATITUDE": "19.4", "GBM_DEVICE_LONGITUDE": "-99.1"},
        prompts=script.prompts(),
        choice=VaultChoice(FileVault(tmp_path / "s.json"), "not_applicable"),
        transport=httpx.MockTransport(handler),
        system="Windows",
        env_file=tmp_path / ".env",
    )

    said = " ".join(script.said)
    assert code == 3
    assert len(seen) == 1
    assert PASSWORD not in said
    assert EMAIL not in said


def test_a_missing_secret_tool_prints_the_install_command_and_asks_for_nothing() -> None:
    script = Script()

    with pytest.raises(UsageError, match="secret-tool is missing"):
        gbm_login.choose_vault(
            VaultChoice(None, "missing"), script.prompts(), "Linux", os_release="ID=ubuntu\nID_LIKE=debian\n"
        )

    assert any("sudo apt install libsecret-tools" in line for line in script.said)
    assert script.questions == []


def test_no_keyring_service_needs_a_typed_yes_before_a_plain_file(tmp_path: Path, monkeypatch) -> None:
    file_choice = VaultChoice(FileVault(tmp_path / "s.json"), "no_service")
    asked_for: list[bool] = []

    def fake_open_vault(*, allow_file: bool = False, system: str | None = None, **_: object) -> VaultChoice:
        asked_for.append(allow_file)
        return file_choice

    monkeypatch.setattr(gbm_session, "open_vault", fake_open_vault)
    declined = Script(asked=["no"])
    with pytest.raises(UsageError, match="nothing was asked or saved"):
        gbm_login.choose_vault(VaultChoice(None, "no_service"), declined.prompts(), "Linux")
    assert any("NOT encrypted" in line for line in declined.said)
    assert asked_for == []

    agreed = Script(asked=["yes"])
    picked = gbm_login.choose_vault(VaultChoice(None, "no_service"), agreed.prompts(), "Linux")
    assert picked is file_choice
    assert asked_for == [True]


def test_main_reports_where_the_session_was_saved_and_never_a_token(tmp_path: Path) -> None:
    script = Script(secret=[PASSWORD, CODE])

    code = gbm_login.main(
        environ={"GBM_EMAIL": EMAIL, "GBM_DEVICE_LATITUDE": "19.4", "GBM_DEVICE_LONGITUDE": "-99.1"},
        prompts=script.prompts(),
        choice=VaultChoice(FileVault(tmp_path / "s.json"), "not_applicable"),
        transport=httpx.MockTransport(mfa_handler([])),
        system="Windows",
        env_file=tmp_path / ".env",
    )

    said = " ".join(script.said)
    assert code == 0
    assert "store: file" in said
    for leaked in ("login-access-token", "login-refresh-token", PASSWORD, CODE):
        assert leaked not in said


def test_the_code_prompt_never_reads_the_environment(tmp_path: Path) -> None:
    script = Script(secret=[PASSWORD, CODE])

    gbm_login.main(
        environ={
            "GBM_EMAIL": EMAIL,
            "GBM_DEVICE_LATITUDE": "19.4",
            "GBM_DEVICE_LONGITUDE": "-99.1",
            "GBM_PASSWORD": "from-env",
            "GBM_CODE": "999999",
        },
        prompts=script.prompts(),
        choice=VaultChoice(FileVault(tmp_path / "s.json"), "not_applicable"),
        transport=httpx.MockTransport(mfa_handler([])),
        system="Windows",
        env_file=tmp_path / ".env",
    )

    assert script.secret == []  # both secrets came from the prompts
    assert gbm_session.load_config({"GBM_PASSWORD": "x"}, tmp_path / ".env").email is None
