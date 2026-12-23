import json
import subprocess
from datetime import date
from xml.etree import ElementTree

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


def write_template(path, *sources: dict):
    path.write_text(json.dumps({"sources": list(sources)}), encoding="utf-8")


def feed(key: str, **extra) -> dict:
    return {"key": key, "url": f"https://{key}.example.com/v3/index.json", **extra}


def nuget_sources(path) -> dict[str, str]:
    root = ElementTree.parse(path).getroot()
    return {
        entry.get("key", ""): entry.get("value", "")
        for entry in root.iter("add")
        if entry.get("value", "").startswith("http")
    }


def test_nuget_sources_are_added_beside_the_ones_the_user_already_has(tmp_path):
    template, user = tmp_path / "template.json", tmp_path / "NuGet.Config"
    write_template(template, feed("team"))
    user.write_text(
        '<configuration><packageSources><add key="nuget.org" value="https://api.nuget.org/v3/index.json" />'
        "</packageSources></configuration>",
        encoding="utf-8",
    )

    result = machine_setup.apply_nuget_sources(template, user, {})

    assert result["added"] == ["team"]
    assert nuget_sources(user) == {
        "nuget.org": "https://api.nuget.org/v3/index.json",
        "team": "https://team.example.com/v3/index.json",
    }


def test_nuget_sources_second_run_changes_nothing(tmp_path):
    template, user = tmp_path / "template.json", tmp_path / "NuGet.Config"
    write_template(template, feed("team"), feed("other"))
    machine_setup.apply_nuget_sources(template, user, {})
    first = user.read_bytes()

    result = machine_setup.apply_nuget_sources(template, user, {})

    assert result["added"] == []
    assert user.read_bytes() == first


def test_nuget_sources_creates_the_user_config_when_it_does_not_exist(tmp_path):
    template, user = tmp_path / "template.json", tmp_path / "nested" / "NuGet.Config"
    write_template(template, feed("team"))

    machine_setup.apply_nuget_sources(template, user, {})

    assert nuget_sources(user) == {"team": "https://team.example.com/v3/index.json"}


def test_nuget_sources_without_a_template_is_reported_not_fatal(tmp_path):
    result = machine_setup.apply_nuget_sources(tmp_path / "missing.json", tmp_path / "NuGet.Config", {})

    assert result["applied"] is False
    assert not (tmp_path / "NuGet.Config").exists()


SENTINEL = "not-a-real-token-1234"


def run_setup(tmp_path, capsys, monkeypatch, *sources: dict, token: str | None = None):
    template, user = tmp_path / "nuget-sources.json", tmp_path / "NuGet.Config"
    write_template(template, *sources)
    monkeypatch.delenv("TEAM_FEED_TOKEN", raising=False)
    if token is not None:
        monkeypatch.setenv("TEAM_FEED_TOKEN", token)
    package_guard.main(
        [
            "--home",
            str(tmp_path / "home"),
            "setup",
            "--settings",
            str(tmp_path / "settings.json"),
            "--nuget-sources",
            str(template),
            "--nuget-config",
            str(user),
        ],
        opener=Router({}),
        sleep=no_sleep,
        run=FakePnpm(),
    )
    return json.loads(capsys.readouterr().out), user


def test_setup_names_a_source_whose_credential_variable_is_not_set(tmp_path, capsys, monkeypatch, pnpm_on_path):
    report, _ = run_setup(tmp_path, capsys, monkeypatch, feed("team", credential_env="TEAM_FEED_TOKEN"))

    assert report["nuget"]["added"] == ["team"]
    assert report["nuget"]["missing_credentials"] == ["team"]


def test_setup_never_prints_or_writes_a_credential_value(tmp_path, capsys, monkeypatch, pnpm_on_path):
    report, user = run_setup(
        tmp_path, capsys, monkeypatch, feed("team", credential_env="TEAM_FEED_TOKEN"), token=SENTINEL
    )

    assert report["nuget"]["missing_credentials"] == []
    assert SENTINEL not in json.dumps(report)
    assert SENTINEL not in user.read_text(encoding="utf-8")


def test_a_source_key_that_exists_with_another_url_is_reported_not_changed(tmp_path):
    template, user = tmp_path / "template.json", tmp_path / "NuGet.Config"
    write_template(template, feed("team"))
    user.write_text(
        '<configuration><packageSources><add key="team" value="https://elsewhere.example.com/v3/index.json" />'
        "</packageSources></configuration>",
        encoding="utf-8",
    )

    result = machine_setup.apply_nuget_sources(template, user, {})

    assert result["added"] == []
    assert result["conflicts"] == ["team"]
    assert nuget_sources(user) == {"team": "https://elsewhere.example.com/v3/index.json"}


def test_nuget_merge_keeps_the_comments_of_the_users_config(tmp_path):
    template, user = tmp_path / "template.json", tmp_path / "NuGet.Config"
    write_template(template, feed("team"))
    user.write_text(
        "<configuration><!-- keep me --><packageSources /></configuration>",
        encoding="utf-8",
    )

    machine_setup.apply_nuget_sources(template, user, {})

    assert "<!-- keep me -->" in user.read_text(encoding="utf-8")


def test_nuget_merge_leaves_the_config_untouched_when_the_write_fails(tmp_path, monkeypatch):
    template, user = tmp_path / "template.json", tmp_path / "NuGet.Config"
    write_template(template, feed("team"))
    original = "<configuration><packageSources /></configuration>"
    user.write_text(original, encoding="utf-8")

    def broken_replace(source, target):
        raise OSError("disk full")

    monkeypatch.setattr(machine_setup.os, "replace", broken_replace)
    with pytest.raises(OSError, match="disk full"):
        machine_setup.apply_nuget_sources(template, user, {})

    assert user.read_text(encoding="utf-8") == original
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_setup_reports_a_nuget_error_beside_the_hook_and_pnpm_it_already_applied(
    tmp_path, capsys, monkeypatch, pnpm_on_path
):
    template = tmp_path / "nuget-sources.json"
    template.write_text("{not json", encoding="utf-8")

    code = package_guard.main(
        [
            "--home",
            str(tmp_path / "home"),
            "setup",
            "--settings",
            str(tmp_path / "settings.json"),
            "--nuget-sources",
            str(template),
            "--nuget-config",
            str(tmp_path / "NuGet.Config"),
        ],
        opener=Router({}),
        sleep=no_sleep,
        run=FakePnpm(),
    )

    report = json.loads(capsys.readouterr().out)
    assert code == package_guard.EXIT_BAD_INPUT
    assert report["hook"]["changed"] is True
    assert report["nuget"]["applied"] is False
    assert "sources" in report["nuget"]["error"]
