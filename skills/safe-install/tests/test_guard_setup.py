import json
import subprocess
from datetime import date

import machine_setup
import package_guard
import pytest
from guard_helpers import Router, no_sleep
from store import ConfigError, parse_config

TODAY = date(2026, 12, 11)
COMMAND = 'uv run --script "C:/x/install_gate.py"'


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_register_hook_keeps_every_other_setting_and_hook(tmp_path):
    settings = tmp_path / "settings.json"
    other = {"matcher": "Edit", "hooks": [{"type": "command", "command": "lint.sh"}]}
    settings.write_text(json.dumps({"model": "opus", "hooks": {"PreToolUse": [other]}}), encoding="utf-8")

    assert machine_setup.register_hook(settings, COMMAND) is True

    written = read(settings)
    assert written["model"] == "opus"
    assert written["hooks"]["PreToolUse"][0] == other
    gate = {"matcher": "Bash|PowerShell", "hooks": [{"type": "command", "command": COMMAND, "timeout": 600}]}
    assert written["hooks"]["PreToolUse"][1] == gate
    assert written["hooks"]["PostToolUse"] == [gate]


def test_register_hook_is_idempotent_and_replaces_an_old_path(tmp_path):
    settings = tmp_path / "settings.json"
    machine_setup.register_hook(settings, 'uv run --script "C:/old/install_gate.py"')

    assert machine_setup.register_hook(settings, COMMAND) is True
    assert machine_setup.register_hook(settings, COMMAND) is False
    assert [group["hooks"][0]["command"] for group in read(settings)["hooks"]["PreToolUse"]] == [COMMAND]


def test_register_hook_refuses_a_broken_settings_file(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text("{oops", encoding="utf-8")

    with pytest.raises(ConfigError, match="cannot be read"):
        machine_setup.register_hook(settings, COMMAND)
    assert settings.read_text(encoding="utf-8") == "{oops"


class FakePnpm:
    def __init__(self, current_exclude: str = "null") -> None:
        self.calls: list[list[str]] = []
        self.current_exclude = current_exclude

    def __call__(self, arguments: list[str]) -> subprocess.CompletedProcess:
        self.calls.append(arguments[1:])
        stdout = self.current_exclude if arguments[2] == "get" else ""
        return subprocess.CompletedProcess(arguments, 0, stdout, "")


@pytest.fixture
def pnpm_on_path(monkeypatch):
    monkeypatch.setattr(machine_setup.shutil, "which", lambda name: "pnpm")


def test_pnpm_cooldown_is_set_in_minutes_and_skips_an_empty_exclude(pnpm_on_path):
    fake = FakePnpm()

    report = machine_setup.apply_pnpm_cooldown(parse_config({"minimum_release_age_days": 7}), TODAY, fake)

    assert report == {"applied": True, "minimumReleaseAge": 10080, "minimumReleaseAgeExclude": []}
    assert ["config", "set", "minimumReleaseAge", "10080", "--location", "global"] in fake.calls
    assert not [call for call in fake.calls if call[:2] == ["config", "set"] and "minimumReleaseAgeExclude" in call]


def test_pnpm_exclude_mirrors_live_trusted_npm_entries(pnpm_on_path):
    config = parse_config(
        {
            "trusted": [
                {"ecosystem": "npm", "name": "@me/*", "reason": "mine"},
                {"ecosystem": "npm", "name": "left-pad", "version": "1.3.0", "reason": "reviewed"},
                {"ecosystem": "npm", "name": "old", "reason": "expired", "expires": "2026-01-01"},
                {"ecosystem": "npm", "name": "bad&name", "reason": "unsafe for cmd"},
                {"ecosystem": "PyPI", "name": "ruff", "reason": "not npm"},
            ]
        }
    )
    fake = FakePnpm()

    report = machine_setup.apply_pnpm_cooldown(config, TODAY, fake)

    assert report["minimumReleaseAgeExclude"] == ["@me/*", "left-pad@1.3.0"]
    assert report["skipped_excludes"] == ["bad&name"]
    exclude = ["config", "set", "minimumReleaseAgeExclude", '["@me/*", "left-pad@1.3.0"]', "--location", "global"]
    assert exclude + ["--json"] in fake.calls


def test_pnpm_exclude_is_cleared_when_trust_was_removed(pnpm_on_path):
    fake = FakePnpm(current_exclude='["@me/*"]')

    machine_setup.apply_pnpm_cooldown(parse_config({}), TODAY, fake)

    assert ["config", "set", "minimumReleaseAgeExclude", "[]", "--location", "global", "--json"] in fake.calls


def test_pnpm_missing_is_reported_not_fatal(monkeypatch):
    monkeypatch.setattr(machine_setup.shutil, "which", lambda name: None)

    assert machine_setup.apply_pnpm_cooldown(parse_config({}), TODAY, FakePnpm())["applied"] is False


def test_main_setup_reports_both_parts(tmp_path, capsys, pnpm_on_path):
    settings = tmp_path / "settings.json"

    code = package_guard.main(
        ["--home", str(tmp_path / "home"), "setup", "--settings", str(settings)],
        opener=Router({}),
        sleep=no_sleep,
        run=FakePnpm(),
    )

    report = json.loads(capsys.readouterr().out)
    assert code == package_guard.EXIT_PASSED
    assert report["hook"]["changed"] is True
    assert report["hook"]["command"].endswith('install_gate.py"')
    assert report["pnpm"]["minimumReleaseAge"] == 10080
