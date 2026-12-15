from datetime import UTC, datetime

import pytest
from guard_helpers import Router, no_sleep
from store import Store
from upgrades import bump_kind, suggest, version_key

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
OLD = "2024-01-01T00:00:00Z"


@pytest.mark.parametrize(
    ("current", "target", "kind"),
    [("9.0.0", "15.1.4", "major"), ("1.2.0", "1.3.0", "minor"), ("10.0.3", "10.0.16", "patch")],
)
def test_bump_kind(current, target, kind):
    assert bump_kind(current, target) == kind


def test_versions_compare_numerically():
    assert version_key("10.0.16") > version_key("10.0.3")


def vulnerability(version: str) -> dict:
    return {"package": f"npm:lib@{version}", "id": "GHSA-1", "severity": "high", "title": "t", "source": "s"}


def router(published: str) -> Router:
    advisory = {
        "affected": [{"package": {"name": "lib"}, "ranges": [{"events": [{"introduced": "0"}, {"fixed": "1.4.0"}]}]}]
    }
    return Router(
        {
            "api.osv.dev": advisory,
            "cve.now": {"affected": [], "checked": 1},
            "registry.npmjs.org": {"time": {"1.4.0": published}},
        }
    )


def test_suggests_the_lowest_fixed_version_that_passes(tmp_path):
    found = suggest([vulnerability("1.2.0")], store=Store(tmp_path), opener=router(OLD), sleep=no_sleep, now=NOW)

    assert found == {"npm:lib@1.2.0": {"to": "1.4.0", "kind": "minor", "clears": None}}


def test_a_fixed_version_that_is_too_new_is_offered_with_its_clear_date(tmp_path):
    found = suggest(
        [vulnerability("1.2.0")], store=Store(tmp_path), opener=router("2026-12-08T10:00:00Z"), sleep=no_sleep, now=NOW
    )

    assert found == {"npm:lib@1.2.0": {"to": "1.4.0", "kind": "minor", "clears": "2026-12-15"}}


def test_no_fix_on_record_gives_no_suggestion(tmp_path):
    opener = Router({"api.osv.dev": {"affected": []}, "cve.now": {"affected": [], "checked": 1}})

    assert suggest([vulnerability("1.2.0")], store=Store(tmp_path), opener=opener, sleep=no_sleep, now=NOW) == {}


def advisory(*ranges: dict) -> dict:
    return {"affected": [{"package": {"name": "lib"}, "ranges": list(ranges)}]}


def test_commit_ranges_and_prereleases_are_not_suggested(tmp_path):
    opener = Router(
        {
            "api.osv.dev": advisory(
                {"type": "GIT", "events": [{"fixed": "9d3fe0c1a2b3c4d5e6f708192a3b4c5d6e7f8091"}]},
                {"type": "ECOSYSTEM", "events": [{"fixed": "1.4.0-beta.1"}, {"fixed": "1.5.0"}]},
            ),
            "cve.now": {"affected": [], "checked": 1},
            "registry.npmjs.org": {"time": {"1.5.0": OLD, "1.4.0-beta.1": OLD}},
        }
    )

    found = suggest([vulnerability("1.2.0")], store=Store(tmp_path), opener=opener, sleep=no_sleep, now=NOW)

    assert found["npm:lib@1.2.0"]["to"] == "1.5.0"


def test_every_vulnerable_package_is_looked_at(tmp_path):
    findings = [{**vulnerability("0.1.0"), "package": f"npm:lib@0.{n}.0"} for n in range(12)]

    found = suggest(findings, store=Store(tmp_path), opener=router(OLD), sleep=no_sleep, now=NOW)

    assert len(found) == 12


def test_the_fixed_versions_of_an_advisory_are_asked_for_once_a_day(tmp_path):
    opener = router(OLD)
    store = Store(tmp_path)

    suggest([vulnerability("1.2.0")], store=store, opener=opener, sleep=no_sleep, now=NOW)
    suggest([vulnerability("1.2.0")], store=store, opener=opener, sleep=no_sleep, now=NOW)

    assert sum("api.osv.dev" in request.full_url for request in opener.requests) == 1
