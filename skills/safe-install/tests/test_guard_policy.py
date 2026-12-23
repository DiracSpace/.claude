import json
import urllib.parse
from datetime import UTC, date, datetime, timedelta

import package_guard
import pytest
from guard_helpers import (
    CONTOSO,
    FEEDS,
    PRIVATE_FEED,
    PUBLIC_CONTOSO,
    Router,
    feed_routes,
    gzipped,
    http_error,
    no_sleep,
    place_lockfile,
    registration,
)
from lockfiles import NPM, PUB, Package
from store import ConfigError, Store, TrustEntry, lockfile_stamp_key, package_stamp_key, parse_config

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
OLD = "2024-01-01T00:00:00Z"
LODASH = Package(NPM, "lodash", "4.17.20")
LEFT_PAD = Package(NPM, "left-pad", "1.3.0")


def affected(package: Package, vuln_id: str, rating: str, *, malicious: bool = False) -> dict:
    return {
        "id": vuln_id,
        "title": vuln_id,
        "rating": rating,
        "malicious": malicious,
        "package": {"ecosystem": package.ecosystem, "name": package.name, "version": package.version},
    }


def registry(published: dict[str, str]):
    """An npm registry answer that gives each package the publish time listed for it."""

    def answer(request) -> dict:
        name = urllib.parse.unquote(request.full_url.rsplit("/", 1)[1])
        return {
            "time": {
                key.rsplit("@", 1)[1]: moment for key, moment in published.items() if key.rsplit("@", 1)[0] == name
            }
        }

    return answer


def router(findings: list[dict], published: dict[str, str] | None = None) -> Router:
    return Router({"cve.now": {"affected": findings, "checked": 1}, "registry.npmjs.org": registry(published or {})})


def write_config(store: Store, **values) -> None:
    store.home.mkdir(parents=True, exist_ok=True)
    store.config_path.write_text(json.dumps(values), encoding="utf-8")


def check(store: Store, packages: list[Package], opener: Router, allowed: set[str] | None = None, **extra):
    return package_guard.run_check(
        packages,
        "test-key",
        "test",
        store=store,
        allowed=allowed or set(),
        opener=opener,
        sleep=no_sleep,
        now=NOW,
        **extra,
    )


@pytest.fixture
def store(tmp_path) -> Store:
    return Store(tmp_path / "home")


def test_clean_old_package_passes_and_writes_the_stamp(store):
    verdict, code = check(store, [LEFT_PAD], router([], {"left-pad@1.3.0": OLD}))

    assert code == package_guard.EXIT_PASSED
    assert verdict.to_json()["verdict"] == "passed"
    assert store.has_valid_stamp("test-key", NOW, 24)


def test_malware_blocks_even_when_allowed_and_trusted(store):
    write_config(store, trusted=[{"ecosystem": "npm", "name": "left-pad", "reason": "mine"}])
    opener = router([affected(LEFT_PAD, "MAL-1", "critical", malicious=True)], {"left-pad@1.3.0": OLD})

    verdict, code = check(store, [LEFT_PAD], opener, allowed={LEFT_PAD.key.lower()})

    assert code == package_guard.EXIT_BLOCKED
    assert [m["id"] for m in verdict.malware] == ["MAL-1"]
    assert not store.has_valid_stamp("test-key", NOW, 24)


def test_vulnerabilities_block_at_the_threshold_and_below_it_warn(store):
    findings = [affected(LODASH, "CVE-HIGH", "high"), affected(LODASH, "CVE-MED", "medium")]

    verdict, code = check(store, [LODASH], router(findings, {"lodash@4.17.20": OLD}))

    assert code == package_guard.EXIT_BLOCKED
    assert [v["id"] for v in verdict.vulnerabilities] == ["CVE-HIGH"]
    assert any("CVE-MED" in warning for warning in verdict.warnings)


def test_threshold_is_read_from_the_config(store):
    write_config(store, block_vulnerabilities_at="critical")

    _, code = check(store, [LODASH], router([affected(LODASH, "CVE-HIGH", "high")], {"lodash@4.17.20": OLD}))

    assert code == package_guard.EXIT_PASSED


def test_trust_does_not_waive_a_vulnerability_but_allow_does(store):
    write_config(store, trusted=[{"ecosystem": "npm", "name": "lodash", "reason": "mine"}])
    opener = router([affected(LODASH, "CVE-HIGH", "high")])

    _, trusted_code = check(store, [LODASH], opener)
    verdict, allowed_code = check(store, [LODASH], opener, allowed={LODASH.key.lower()})

    assert trusted_code == package_guard.EXIT_BLOCKED
    assert allowed_code == package_guard.EXIT_PASSED
    assert verdict.waived == [{"package": LODASH.key, "check": "vulnerability CVE-HIGH", "by": "--allow"}]


def test_a_version_younger_than_the_minimum_age_blocks(store):
    fresh = (NOW - timedelta(days=2)).isoformat()

    verdict, code = check(store, [LEFT_PAD], router([], {"left-pad@1.3.0": fresh}))

    assert code == package_guard.EXIT_BLOCKED
    assert verdict.too_new == [{"package": LEFT_PAD.key, "published": fresh, "age_days": 2.0}]


def test_trusted_names_skip_the_age_check(store):
    write_config(store, trusted=[{"ecosystem": "npm", "name": "left-*", "reason": "mine"}])
    opener = router([], {"left-pad@1.3.0": (NOW - timedelta(days=1)).isoformat()})

    _, code = check(store, [LEFT_PAD], opener)

    assert code == package_guard.EXIT_PASSED
    assert not [url for url in opener.urls() if "registry.npmjs.org" in url]


def test_expired_trust_no_longer_applies(store):
    write_config(store, trusted=[{"ecosystem": "npm", "name": "left-pad", "reason": "old", "expires": "2026-01-01"}])

    _, code = check(store, [LEFT_PAD], router([], {"left-pad@1.3.0": (NOW - timedelta(days=1)).isoformat()}))

    assert code == package_guard.EXIT_BLOCKED


def test_an_unknown_publish_date_blocks(store):
    opener = Router({"cve.now": {"affected": [], "checked": 1}, "registry.npmjs.org": http_error(404)})

    verdict, code = check(store, [LEFT_PAD], opener)

    assert code == package_guard.EXIT_BLOCKED
    assert verdict.unknown_age[0]["package"] == LEFT_PAD.key


def test_cvenow_saying_a_release_is_not_recent_skips_the_registry(store):
    rows = [
        {
            "ecosystem": "npm",
            "name": "left-pad",
            "version": "1.3.0",
            "advisoryState": "no_known_advisories",
            "recentRelease": False,
        }
    ]
    opener = Router({"cve.now": {"affected": [], "packages": rows}})

    _, code = check(store, [LEFT_PAD], opener)

    assert code == package_guard.EXIT_PASSED
    assert opener.urls() == ["https://cve.now/api/v1/check"]


def test_non_registry_packages_block_unless_trusted(store):
    forked = Package(NPM, "forked", "https://example.test/forked.tgz", registry=False)

    verdict, code = check(store, [forked], Router({}))
    write_config(store, trusted=[{"ecosystem": "npm", "name": "forked", "reason": "my fork"}])
    _, trusted_code = check(store, [forked], Router({}))

    assert code == package_guard.EXIT_BLOCKED
    assert verdict.unverifiable == [forked.key]
    assert trusted_code == package_guard.EXIT_PASSED


def test_private_trusted_packages_are_never_sent_anywhere(store):
    write_config(store, trusted=[{"ecosystem": "npm", "name": "@work/*", "reason": "feed", "private": True}])
    opener = Router({})

    verdict, code = check(store, [Package(NPM, "@work/lib", "1.0.0")], opener)

    assert code == package_guard.EXIT_PASSED
    assert opener.requests == []
    assert "private" in verdict.warnings[0]


def test_no_reachable_database_is_exit_3_and_writes_no_stamp(store):
    opener = Router({"cve.now": http_error(500), "api.osv.dev": http_error(500)})

    verdict, code = check(store, [Package(PUB, "http", "1.0.0")], opener)

    assert code == package_guard.EXIT_UNREACHABLE
    assert verdict.to_json()["verdict"] == "blocked"
    assert not store.has_valid_stamp("test-key", NOW, 24)


def test_stamps_expire(store):
    store.write_stamp("k", NOW, "x")

    assert store.has_valid_stamp("k", NOW + timedelta(hours=23), 24)
    assert not store.has_valid_stamp("k", NOW + timedelta(hours=25), 24)
    assert not store.has_valid_stamp("other", NOW, 24)


def test_main_check_prints_the_verdict_and_stamps_the_lockfile_hash(tmp_path, capsys):
    lockfile = place_lockfile(tmp_path, "pubspec.lock", "pubspec.lock")
    home = tmp_path / "home"
    write_config(Store(home), trusted=[{"ecosystem": "Pub", "name": "my_fork", "reason": "mine"}])
    opener = Router(
        {
            "querybatch": {"results": [{}]},
            "pub.dev": {"versions": [{"version": "2.11.0", "published": OLD}]},
        }
    )

    code = package_guard.main(["--home", str(home), "check", str(lockfile)], opener=opener, sleep=no_sleep, now=NOW)

    assert code == package_guard.EXIT_PASSED
    assert json.loads(capsys.readouterr().out)["verdict"] == "passed"
    assert Store(home).has_valid_stamp(lockfile_stamp_key(lockfile), NOW, 24)


def test_main_check_package_stamps_the_version(tmp_path, capsys):
    home = tmp_path / "home"

    code = package_guard.main(
        ["--home", str(home), "check-package", "npm", "left-pad", "1.3.0"],
        opener=router([], {"left-pad@1.3.0": OLD}),
        sleep=no_sleep,
        now=NOW,
    )

    assert code == package_guard.EXIT_PASSED
    assert Store(home).has_valid_stamp(package_stamp_key(LEFT_PAD), NOW, 24)


@pytest.mark.parametrize(
    "argv",
    [
        ["check", "{tmp}/package-lock.json"],
        ["check-package", "cargo", "serde", "1.0.0"],
        ["check-package", "npm", "left-pad", "1.3.0", "--allow", "left-pad"],
    ],
)
def test_main_bad_input_is_exit_2(tmp_path, capsys, argv):
    (tmp_path / "package-lock.json").write_text("{}", encoding="utf-8")

    args = [arg.format(tmp=tmp_path) for arg in argv]

    code = package_guard.main(["--home", str(tmp_path / "home"), *args], opener=Router({}), sleep=no_sleep, now=NOW)

    assert code == package_guard.EXIT_BAD_INPUT
    assert capsys.readouterr().err.startswith("error:")


def test_main_trust_adds_and_replaces_an_entry(tmp_path, capsys):
    home = tmp_path / "home"
    base = ["--home", str(home), "trust", "npm", "@me/*"]

    package_guard.main([*base, "--reason", "first"])
    package_guard.main([*base, "--reason", "second", "--expires", "2027-01-31"])

    config = Store(home).load_config()
    assert config.trusted == (TrustEntry(NPM, "@me/*", "second", expires=date(2027, 1, 31)),)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"minimum_release_age_days": -1}, "minimum_release_age_days"),
        ({"block_vulnerabilities_at": "severe"}, "block_vulnerabilities_at"),
        ({"trusted": [{"ecosystem": "npm", "name": "x"}]}, "reason"),
        ({"trusted": [{"ecosystem": "cargo", "name": "x", "reason": "r"}]}, "unknown ecosystem"),
    ],
)
def test_invalid_config_is_refused(raw, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(raw)


def test_malware_only_ignores_cves_age_and_source(store):
    forked = Package(NPM, "forked", "https://example.test/forked.tgz", registry=False)
    opener = router([affected(LODASH, "CVE-HIGH", "critical")])

    verdict, code = package_guard.run_check(
        [LODASH, forked], "k", "t", store=store, opener=opener, sleep=no_sleep, now=NOW, malware_only=True
    )

    assert code == package_guard.EXIT_PASSED
    assert verdict.to_json()["vulnerabilities"] == [] and verdict.unverifiable == []
    assert not [url for url in opener.urls() if "registry.npmjs.org" in url]


def test_a_blocked_full_check_is_remembered_and_a_malware_only_one_is_not(store):
    opener = router([affected(LODASH, "CVE-HIGH", "high")])

    package_guard.run_check([LODASH], "full", "t", store=store, opener=opener, sleep=no_sleep, now=NOW)
    package_guard.run_check(
        [LODASH], "quick", "t", store=store, opener=opener, sleep=no_sleep, now=NOW, malware_only=True
    )

    assert store.has_failure("full")
    assert not store.has_failure("quick")


@pytest.mark.parametrize("pattern", ["*", "@*/*", "?eft-pad", "[a-z]*"])
def test_trust_refuses_a_pattern_that_matches_everything(tmp_path, capsys, pattern):
    code = package_guard.main(["--home", str(tmp_path), "trust", "npm", pattern, "--reason", "x"])

    assert code == package_guard.EXIT_BAD_INPUT
    assert "must start with a package name or a scope" in capsys.readouterr().err
    with pytest.raises(ConfigError):
        parse_config({"trusted": [{"ecosystem": "npm", "name": pattern, "reason": "x"}]})


def test_a_package_found_only_on_a_private_feed_passes_on_its_age_and_stays_off_the_public_scan(store):
    opener = Router({PUBLIC_CONTOSO: http_error(404), **feed_routes(OLD)})

    verdict, code = check(store, [CONTOSO], opener, feeds=FEEDS)

    assert code == package_guard.EXIT_PASSED
    assert not any("cve.now" in url or "osv.dev" in url for url in opener.urls())
    assert verdict.to_json()["served_by"] == {CONTOSO.key: "feed.example.com"}
    assert any("feed.example.com" in warning and "no malware or CVE check" in warning for warning in verdict.warnings)


def test_a_package_found_only_on_a_private_feed_is_blocked_while_it_is_inside_the_cooldown(store):
    opener = Router({PUBLIC_CONTOSO: http_error(404), **feed_routes("2026-12-10T00:00:00Z")})

    verdict, code = check(store, [CONTOSO], opener, feeds=FEEDS)

    assert code == package_guard.EXIT_BLOCKED
    assert [entry["package"] for entry in verdict.too_new] == [CONTOSO.key]


def test_a_name_the_public_registry_also_knows_is_still_scanned_for_malware(store):
    opener = Router(
        {
            PUBLIC_CONTOSO: gzipped(registration(OLD)),
            "cve.now": {"affected": [affected(CONTOSO, "MAL-2026-1", "critical", malicious=True)], "checked": 1},
            **feed_routes(OLD),
        }
    )

    verdict, code = check(store, [CONTOSO], opener, feeds=FEEDS)

    assert code == package_guard.EXIT_BLOCKED
    assert [finding["id"] for finding in verdict.malware] == ["MAL-2026-1"]
    assert any(body["packages"][0]["name"] == CONTOSO.name for body in opener.bodies("cve.now"))


def test_a_name_no_feed_knows_is_blocked_with_one_reason(store):
    routes = {PUBLIC_CONTOSO: http_error(404), **feed_routes(OLD)}
    routes["feed.example.com/nuget/reg/contoso.example.models/index.json"] = http_error(404)
    opener = Router(routes)

    verdict, code = check(store, [CONTOSO], opener, feeds=FEEDS)

    assert code == package_guard.EXIT_BLOCKED
    assert [entry["reason"] for entry in verdict.unknown_age] == [
        "no such package on any feed (asked: api.nuget.org, feed.example.com)"
    ]


@pytest.fixture
def private_feed_only_project(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    (project / "nuget.config").write_text(
        f'<configuration><packageSources><clear /><add key="team" value="{PRIVATE_FEED}" /></packageSources>'
        "</configuration>",
        encoding="utf-8",
    )
    monkeypatch.setattr(package_guard, "default_user_nuget_config", lambda: tmp_path / "no-user-config")
    monkeypatch.chdir(project)
    return project


def test_check_package_reads_the_feeds_of_the_nuget_config_in_the_working_folder(
    tmp_path, capsys, private_feed_only_project
):
    opener = Router({PUBLIC_CONTOSO: http_error(404), **feed_routes(OLD)})

    code = package_guard.main(
        ["--home", str(tmp_path / "home"), "check-package", "NuGet", CONTOSO.name, CONTOSO.version],
        opener=opener,
        sleep=no_sleep,
        now=NOW,
    )

    body = json.loads(capsys.readouterr().out)
    assert code == package_guard.EXIT_PASSED
    assert body["served_by"] == {CONTOSO.key: "feed.example.com"}


def test_check_package_refuses_an_unreadable_nuget_config_with_its_name(tmp_path, capsys, private_feed_only_project):
    (private_feed_only_project / "nuget.config").write_text("<configuration><oops", encoding="utf-8")

    code = package_guard.main(
        ["--home", str(tmp_path / "home"), "check-package", "NuGet", CONTOSO.name, CONTOSO.version],
        opener=Router({}),
        sleep=no_sleep,
        now=NOW,
    )

    assert code == package_guard.EXIT_BAD_INPUT
    assert "nuget.config" in capsys.readouterr().err
