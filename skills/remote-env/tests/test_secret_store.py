import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import secret_store  # noqa: E402


class FakeKeyring:
    """Stands in for `secret-tool`, recording every call so a test can check the secret never reaches argv."""

    def __init__(self, *, lookup_stderr: str = "") -> None:
        self.items: dict[str, str] = {}
        self.calls: list[list[str]] = []
        self.lookup_stderr = lookup_stderr

    def __call__(self, command, input=None, **kwargs):  # noqa: A002 - mirrors subprocess.run
        self.calls.append(command)
        action, account = command[1], command[-1]
        if action == "lookup":
            value = self.items.get(account)
            code = 0 if value is not None else 1
            return subprocess.CompletedProcess(command, code, value or "", self.lookup_stderr)
        if action == "store":
            self.items[account] = input or ""
            return subprocess.CompletedProcess(command, 0, "", "")
        self.items.pop(account, None)
        return subprocess.CompletedProcess(command, 0, "", "")


def test_secret_service_round_trip_keeps_the_secret_off_the_command_line():
    keyring = FakeKeyring()
    store = secret_store.SecretServiceStore(keyring)

    store.put("constelutions/production/app", "hunter22")

    assert store.get("constelutions/production/app") == "hunter22"
    assert all("hunter22" not in " ".join(call) for call in keyring.calls)


def test_secret_service_delete_reports_whether_it_existed():
    store = secret_store.SecretServiceStore(FakeKeyring())
    store.put("a/b/c", "value")

    assert store.delete("a/b/c") is True
    assert store.delete("a/b/c") is False


def test_dpapi_store_round_trip_with_a_fake_codec(tmp_path):
    def codec(function: str, data: bytes) -> bytes:
        return data[::-1]

    store = secret_store.DpapiStore(tmp_path, codec)

    store.put("edwire/qa/app", "pa55word")

    assert store.get("edwire/qa/app") == "pa55word"
    assert b"pa55word" not in next(tmp_path.iterdir()).read_bytes()
    assert store.delete("edwire/qa/app") is True
    assert store.get("edwire/qa/app") is None


@pytest.mark.parametrize(
    ("which_result", "stderr", "expected"),
    [
        (None, "", "missing"),
        ("/usr/bin/secret-tool", "", "ready"),
        ("/usr/bin/secret-tool", "Cannot autolaunch D-Bus", "no_service"),
    ],
)
def test_probe_secret_tool(which_result, stderr, expected):
    state = secret_store.probe_secret_tool(lambda _: which_result, FakeKeyring(lookup_stderr=stderr))

    assert state == expected


def test_open_store_on_linux_without_secret_tool_names_the_install():
    store, reason = secret_store.open_store(system="Linux", which=lambda _: None, runner=FakeKeyring())

    assert store is None
    assert "secret-tool is not installed" in reason


def test_open_store_on_windows_uses_dpapi(tmp_path):
    store, reason = secret_store.open_store(system="Windows", folder=tmp_path)

    assert isinstance(store, secret_store.DpapiStore)
    assert reason == "Windows DPAPI"


def test_open_store_elsewhere_has_no_store():
    store, reason = secret_store.open_store(system="Darwin")

    assert store is None
    assert "Darwin" in reason


@pytest.mark.parametrize(
    ("os_release", "expected"),
    [
        ('ID=ubuntu\nID_LIKE="debian"', "apt"),
        ("ID=cachyos\nID_LIKE=arch", "pacman"),
        ("ID=fedora", "dnf"),
        ("ID=unknown", "libsecret"),
    ],
)
def test_install_command(os_release, expected):
    assert expected in secret_store.install_command(os_release)
