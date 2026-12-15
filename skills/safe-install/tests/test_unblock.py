import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import unblock
from guard_helpers import Router, no_sleep
from store import Store

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
PROJECT = Path("project-under-test").resolve()


def verdict_json(**parts) -> dict:
    body = {
        "verdict": "blocked",
        "malware": [],
        "vulnerabilities": [],
        "too_new": [],
        "unknown_age": [],
        "unverifiable": [],
    }
    return body | parts


def record(verdict: dict, *, checked_at: datetime = NOW, **extra) -> dict:
    return {
        "checked_at": checked_at.isoformat(),
        "lockfiles": [str(PROJECT / "pnpm-lock.yaml")],
        "report": "THE REPORT",
        "verdict": verdict,
        **extra,
    }


def run(tmp_path, *argv: str, saved: dict | None = None, cwd: Path | None = None) -> int:
    if saved is not None:
        Store(tmp_path).write_verdict(saved)
    return unblock.main(
        ["--home", str(tmp_path), *argv], opener=Router({}), sleep=no_sleep, now=NOW, cwd=cwd or PROJECT
    )


def test_plan_prints_the_saved_report(tmp_path, capsys):
    assert run(tmp_path, "plan", saved=record(verdict_json())) == 0
    assert capsys.readouterr().out.strip() == "THE REPORT"


def test_plan_json_separates_bump_wait_and_ignore(tmp_path, capsys):
    saved = record(
        verdict_json(
            vulnerabilities=[{"package": "NuGet:A@1.0.0", "id": "CVE-1", "severity": "high"}],
            too_new=[{"package": "NuGet:B@2.0.0", "published": "2026-12-08T10:00:00+00:00", "age_days": 3.0}],
            unknown_age=[{"package": "NuGet:C@3.0.0", "reason": "none"}],
        ),
        upgrades={"NuGet:A@1.0.0": {"to": "1.0.5", "kind": "patch", "clears": None}},
        clears_on={"NuGet:B@2.0.0": "2026-12-15"},
    )

    run(tmp_path, "plan", "--json", saved=saved)

    body = json.loads(capsys.readouterr().out)
    assert body["bump"] == {"NuGet:A@1.0.0": "1.0.5"}
    assert body["wait"] == {"NuGet:B@2.0.0": "2026-12-15"}
    assert body["ignore"] == ["NuGet:A@1.0.0", "NuGet:B@2.0.0", "NuGet:C@3.0.0"]
    assert not body["stale"]


def test_a_stale_check_is_not_acted_on(tmp_path, capsys):
    saved = record(verdict_json(), checked_at=NOW - timedelta(hours=25))

    assert run(tmp_path, "ignore", "--all", saved=saved) == unblock.EXIT_BAD_INPUT
    assert "too old" in capsys.readouterr().out


def test_ignore_refuses_malware(tmp_path, capsys):
    saved = record(verdict_json(malware=[{"package": "npm:x@1", "id": "MAL-1", "title": "bad"}]))

    assert run(tmp_path, "ignore", "npm:x@1", saved=saved) == unblock.EXIT_BAD_INPUT
    assert "Malware is never ignored" in capsys.readouterr().out


def test_ignore_refuses_a_version_the_last_check_did_not_block(tmp_path, capsys):
    assert run(tmp_path, "ignore", "npm:y@1", saved=record(verdict_json())) == unblock.EXIT_BAD_INPUT
    assert "Not in the last check: npm:y@1" in capsys.readouterr().out


def test_ignore_needs_names_or_all(tmp_path, capsys):
    assert run(tmp_path, "ignore", saved=record(verdict_json())) == unblock.EXIT_BAD_INPUT
    assert "--all" in capsys.readouterr().out


def test_without_a_recorded_check_there_is_nothing_to_do(tmp_path, capsys):
    assert run(tmp_path, "plan") == unblock.EXIT_BAD_INPUT
    assert "No blocked check on record" in capsys.readouterr().out


def test_a_check_for_another_project_is_not_shown_or_acted_on(tmp_path, capsys):
    saved = record(verdict_json())

    assert run(tmp_path, "plan", saved=saved, cwd=tmp_path / "other") == unblock.EXIT_BAD_INPUT
    assert "The last check was for" in capsys.readouterr().out
    assert run(tmp_path, "ignore", "--all", cwd=tmp_path / "other") == unblock.EXIT_BAD_INPUT


def test_a_folder_above_the_lockfile_is_the_same_project(tmp_path):
    assert run(tmp_path, "plan", saved=record(verdict_json()), cwd=PROJECT.parent) == 0
