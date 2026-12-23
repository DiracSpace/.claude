import urllib.error
from datetime import UTC, datetime

import pytest
import sources
from guard_helpers import InOrder, Router, fixture_json, gzipped, http_error, no_sleep
from lockfiles import NPM, NUGET, PSGALLERY, PUB, PUBLIC_NUGET_FEED, PYPI, Package
from sources import SourceError, http_json, parse_moment, published_dates, scan

LODASH = Package(NPM, "lodash", "4.17.20")
LEFT_PAD = Package(NPM, "left-pad", "1.3.0")
HTTP = Package(PUB, "http", "0.13.0")
PSREADLINE = Package(PSGALLERY, "PSReadLine", "2.3.6")

OSV_EMPTY = {"results": [{}]}


def cvenow_answer(**extra) -> dict:
    answer = fixture_json("cvenow_check.json")
    answer.pop("unsupported", None)
    answer.update(extra)
    return answer


def test_cvenow_findings_keep_the_rating_and_only_cvenow_packages_are_sent():
    router = Router({"cve.now": cvenow_answer()})

    result = scan([LODASH, LEFT_PAD], opener=router, sleep=no_sleep, vuln_cache={})

    assert result.sources == ["cve.now"]
    assert {(f.id, f.severity, f.kind) for f in result.findings} == {
        ("CVE-2020-28500", "medium", "vulnerability"),
        ("CVE-2021-23337", "high", "vulnerability"),
        ("CVE-2026-4800", "high", "vulnerability"),
        ("CVE-2025-13465", "medium", "vulnerability"),
    }
    assert router.bodies("cve.now") == [
        {
            "packages": [
                {"ecosystem": "npm", "name": "lodash", "version": "4.17.20"},
                {"ecosystem": "npm", "name": "left-pad", "version": "1.3.0"},
            ]
        }
    ]


def test_cvenow_marks_malware_by_flag_or_mal_advisory():
    flagged = {"id": "X-1", "package": {"ecosystem": "npm", "name": "left-pad", "version": "1.3.0"}, "malicious": True}
    by_id = {
        "id": "X-2",
        "package": {"ecosystem": "npm", "name": "lodash", "version": "4.17.20"},
        "advisories": ["MAL-2025-1"],
    }
    router = Router({"cve.now": {"affected": [flagged, by_id], "checked": 2}})

    result = scan([LODASH, LEFT_PAD], opener=router, sleep=no_sleep, vuln_cache={})

    assert [(f.package, f.kind, f.severity) for f in result.findings] == [
        (LEFT_PAD, "malware", "critical"),
        (LODASH, "malware", "critical"),
    ]


def test_pub_goes_to_osv_and_psgallery_is_reported_unscanned():
    router = Router({"api.osv.dev/v1/querybatch": {"results": [{"vulns": [{"id": "MAL-2025-9", "modified": "x"}]}]}})

    result = scan([HTTP, PSREADLINE], opener=router, sleep=no_sleep, vuln_cache={})

    assert result.sources == ["osv.dev"]
    assert [(f.package, f.kind) for f in result.findings] == [(HTTP, "malware")]
    assert result.unscanned == [PSREADLINE]
    assert any("PowerShell Gallery" in note for note in result.notes)
    assert router.bodies("querybatch") == [
        {"queries": [{"package": {"ecosystem": "Pub", "name": "http"}, "version": "0.13.0"}]}
    ]


def test_unconfirmed_cvenow_rows_are_asked_again_at_osv():
    rows = [
        {"ecosystem": "npm", "name": "lodash", "version": "4.17.20", "advisoryState": "has_advisories"},
        {
            "ecosystem": "npm",
            "name": "left-pad",
            "version": "1.3.0",
            "advisoryState": "unconfirmed",
            "recentRelease": True,
        },
    ]
    router = Router({"cve.now": cvenow_answer(packages=rows), "querybatch": OSV_EMPTY})

    result = scan([LODASH, LEFT_PAD], opener=router, sleep=no_sleep, vuln_cache={})

    assert result.sources == ["cve.now", "osv.dev"]
    assert result.recent == {"npm:left-pad@1.3.0": True}
    assert router.bodies("querybatch")[0]["queries"][0]["package"]["name"] == "left-pad"


def test_cvenow_failure_falls_back_to_osv_and_reads_severity_once():
    router = Router(
        {
            "cve.now": http_error(503),
            "querybatch": {"results": fixture_json("osv_querybatch.json")["results"][:1]},
            "api.osv.dev/v1/vulns/": fixture_json("osv_vuln_ghsa.json"),
        }
    )
    cache: dict = {}

    result = scan([LODASH], opener=router, sleep=no_sleep, vuln_cache=cache)

    assert result.sources == ["osv.dev"]
    assert any("cve.now failed" in note for note in result.notes)
    assert {f.severity for f in result.findings} == {"high"}
    assert len(cache) == 4
    vuln_requests = [url for url in router.urls() if "/v1/vulns/" in url]
    assert len(vuln_requests) == 4

    scan([LODASH], opener=router, sleep=no_sleep, vuln_cache=cache)

    assert len([url for url in router.urls() if "/v1/vulns/" in url]) == 4


def test_both_databases_failing_raises():
    router = Router({"cve.now": http_error(500), "querybatch": urllib.error.URLError("down")})

    with pytest.raises(SourceError, match="no advisory database could be read"):
        scan([LODASH], opener=router, sleep=no_sleep, vuln_cache={})


def test_osv_pages_are_followed():
    router = Router(
        {
            "querybatch": InOrder(
                {"results": [{"vulns": [{"id": "MAL-1", "modified": "x"}], "next_page_token": "abc"}]},
                {"results": [{"vulns": [{"id": "MAL-2", "modified": "x"}]}]},
            ),
        }
    )

    result = scan([HTTP], opener=router, sleep=no_sleep, vuln_cache={})

    assert [f.id for f in result.findings] == ["MAL-1", "MAL-2"]
    assert router.bodies("querybatch")[1]["queries"][0]["page_token"] == "abc"


def test_http_json_retries_429_waiting_as_asked():
    waits: list[float] = []
    router = Router({"example.test": InOrder(http_error(429, {"Retry-After": "7"}), {"ok": True})})

    assert http_json("https://example.test/x", opener=router, sleep=waits.append) == {"ok": True}
    assert waits == [7.0]


def test_http_json_gives_up_after_the_retries():
    router = Router({"example.test": http_error(429)})

    with pytest.raises(SourceError, match="HTTP 429"):
        http_json("https://example.test/x", opener=router, sleep=no_sleep)
    assert len(router.requests) == sources.RETRIES + 1


def test_http_json_reads_gzip_and_refuses_non_json():
    assert http_json("https://example.test", opener=Router({"example": gzipped({"a": 1})}), sleep=no_sleep) == {"a": 1}
    with pytest.raises(SourceError, match="not JSON"):
        http_json("https://example.test", opener=Router({"example": b"<html>"}), sleep=no_sleep)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2015-03-24T00:12:24.039Z", datetime(2015, 3, 24, 0, 12, 24, 39000, tzinfo=UTC)),
        ("2026-10-17T02:55:38.085813876Z", datetime(2026, 10, 17, 2, 55, 38, 85813, tzinfo=UTC)),
        ("2024-10-03T18:06:27.677", datetime(2024, 10, 3, 18, 6, 27, 677000, tzinfo=UTC)),
        ("1900-01-01T00:00:00+00:00", None),
        ("not a date", None),
    ],
)
def test_parse_moment(text, expected):
    assert parse_moment(text) == expected


def test_published_dates_reads_each_registry_and_caches_hits():
    router = Router(
        {
            "registry.npmjs.org/@types%2Fnode": {"time": {"20.11.0": "2024-01-10T00:00:00Z"}},
            "pypi.org/pypi/requests/2.32.3/json": {
                "urls": [
                    {"upload_time_iso_8601": "2024-05-29T15:37:47.987Z"},
                    {"upload_time_iso_8601": "2024-05-29T15:37:49.000Z"},
                ]
            },
            "pub.dev/api/packages/http": {"versions": [{"version": "0.13.0", "published": "2021-03-01T00:00:00Z"}]},
            "registration5-gz-semver2/newtonsoft.json/index.json": gzipped(
                {"items": [{"@id": "https://api.nuget.org/page/1"}]}
            ),
            "api.nuget.org/page/1": {
                "items": [{"catalogEntry": {"version": "13.0.3", "published": "2023-03-08T07:42:54.647+00:00"}}]
            },
            "powershellgallery.com": b"<d:Published m:type='Edm.DateTime'>2024-10-03T18:06:27.677</d:Published>",
        }
    )
    packages = [
        Package(NPM, "@types/node", "20.11.0"),
        Package(PYPI, "requests", "2.32.3"),
        HTTP,
        Package(NUGET, "Newtonsoft.Json", "13.0.3"),
        PSREADLINE,
    ]
    cache: dict = {}

    dates, errors = published_dates(packages, opener=router, sleep=no_sleep, cache=cache)

    assert errors == {}
    assert dates["PyPI:requests@2.32.3"] == datetime(2024, 5, 29, 15, 37, 47, 987000, tzinfo=UTC)
    assert dates["NuGet:Newtonsoft.Json@13.0.3"] == datetime(2023, 3, 8, 7, 42, 54, 647000, tzinfo=UTC)
    assert all(dates[p.key] for p in packages)
    assert len(cache) == 5

    requests_before = len(router.requests)
    published_dates(packages, opener=router, sleep=no_sleep, cache=cache)
    assert len(router.requests) == requests_before


def test_published_dates_reports_failures_without_caching_them():
    router = Router({"registry.npmjs.org": http_error(404)})
    cache: dict = {}

    dates, errors = published_dates([LEFT_PAD], opener=router, sleep=no_sleep, cache=cache)

    assert dates == {"npm:left-pad@1.3.0": None}
    assert "404" in errors["npm:left-pad@1.3.0"]
    assert cache == {}


def test_psgallery_rejects_names_that_would_change_the_query():
    router = Router({})

    dates, errors = published_dates(
        [Package(PSGALLERY, "x',Version='1", "1.0")], opener=router, sleep=no_sleep, cache={}
    )

    assert "not a valid PowerShell Gallery name" in next(iter(errors.values()))
    assert router.requests == []


PRIVATE_FEED = "https://feed.example.com/nuget/v3/index.json"
CONTOSO = Package(NUGET, "Contoso.Example.Models", "10.0.0")
PUBLIC_REGISTRATION = "registration5-gz-semver2/contoso.example.models/index.json"


def private_feed_routes(**extra) -> dict:
    return {
        "feed.example.com/nuget/v3/index.json": {
            "resources": [
                {"@id": "https://feed.example.com/nuget/search/", "@type": "SearchQueryService"},
                {"@id": "https://feed.example.com/nuget/reg/", "@type": "RegistrationsBaseUrl/3.6.0"},
            ]
        },
        "feed.example.com/nuget/reg/contoso.example.models/index.json": {
            "items": [{"items": [{"catalogEntry": {"version": "10.0.0", "published": "2025-01-02T03:04:05+00:00"}}]}]
        },
        **extra,
    }


def test_nuget_date_comes_from_the_feed_that_serves_the_version():
    router = Router({PUBLIC_REGISTRATION: http_error(404), **private_feed_routes()})
    served_by: dict = {}

    dates, errors = published_dates(
        [CONTOSO],
        opener=router,
        sleep=no_sleep,
        cache={},
        feeds=[PUBLIC_NUGET_FEED, PRIVATE_FEED],
        served_by=served_by,
    )

    assert errors == {}
    assert dates[CONTOSO.key] == datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert served_by == {CONTOSO.key: "feed.example.com"}


def ask_contoso(router):
    return published_dates([CONTOSO], opener=router, sleep=no_sleep, cache={}, feeds=[PUBLIC_NUGET_FEED, PRIVATE_FEED])


def test_a_package_no_feed_knows_is_reported_once_naming_every_feed():
    router = Router(
        {
            PUBLIC_REGISTRATION: http_error(404),
            "feed.example.com/nuget/v3/index.json": private_feed_routes()["feed.example.com/nuget/v3/index.json"],
            "feed.example.com/nuget/reg/": http_error(404),
        }
    )

    dates, errors = ask_contoso(router)

    assert dates[CONTOSO.key] is None
    assert errors[CONTOSO.key] == "no such package on any feed (asked: api.nuget.org, feed.example.com)"


def test_a_feed_that_answers_401_is_reported_as_needing_authentication_by_host():
    router = Router({PUBLIC_REGISTRATION: http_error(404), "feed.example.com/nuget/v3/index.json": http_error(401)})

    _, errors = ask_contoso(router)

    assert "feed.example.com requires authentication (HTTP 401)" in errors[CONTOSO.key]
    assert "api.nuget.org has no such package" in errors[CONTOSO.key]


def test_a_feed_that_serves_the_version_wins_over_an_earlier_feed_that_failed():
    router = Router({PUBLIC_REGISTRATION: http_error(500), **private_feed_routes()})

    dates, errors = ask_contoso(router)

    assert errors == {}
    assert dates[CONTOSO.key] == datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC)


def test_a_registration_service_on_plain_http_is_not_followed():
    router = Router(
        {
            PUBLIC_REGISTRATION: http_error(404),
            "feed.example.com/nuget/v3/index.json": {
                "resources": [{"@id": "http://internal.example.com/reg/", "@type": "RegistrationsBaseUrl/3.6.0"}]
            },
        }
    )

    _, errors = ask_contoso(router)

    assert "feed.example.com lists no registration service" in errors[CONTOSO.key]
    assert not any("internal.example.com" in url for url in router.urls())


def test_an_authentication_failure_leads_the_combined_message():
    router = Router({PUBLIC_REGISTRATION: http_error(404), "feed.example.com/nuget/v3/index.json": http_error(403)})

    _, errors = ask_contoso(router)

    assert errors[CONTOSO.key].startswith("feed.example.com requires authentication (HTTP 403)")


def test_the_public_registry_is_asked_once_for_a_package_it_knows_when_it_is_first_in_line():
    router = Router(
        {
            PUBLIC_REGISTRATION: gzipped(
                private_feed_routes()["feed.example.com/nuget/reg/contoso.example.models/index.json"]
            )
        }
    )
    index_cache: dict = {}

    known = sources.public_nuget_names([CONTOSO], opener=router, sleep=no_sleep, index_cache=index_cache)
    dates, _ = published_dates(
        [CONTOSO], opener=router, sleep=no_sleep, cache={}, feeds=[PUBLIC_NUGET_FEED], index_cache=index_cache
    )

    assert known == {CONTOSO.key}
    assert dates[CONTOSO.key] == datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert sum(PUBLIC_REGISTRATION in url for url in router.urls()) == 1
