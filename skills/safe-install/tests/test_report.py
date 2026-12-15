import pytest
from guard_helpers import SCRIPTS  # noqa: F401  (puts the scripts folder on sys.path)
from package_guard import Verdict
from report import blocked_packages, clear_dates, ignorable, merge, render, split_key


def vulnerability(package: str, id: str, severity: str = "high") -> dict:
    return {"package": package, "id": id, "kind": "vulnerability", "severity": severity, "title": "t", "source": "s"}


def too_new(package: str, published: str = "2026-12-08T10:00:00+00:00") -> dict:
    return {"package": package, "published": published, "age_days": 6.0}


def text_of(verdict: Verdict, upgrades: dict | None = None) -> str:
    return render(verdict, minimum_age_days=7, upgrades=upgrades)


def test_split_key_reads_scoped_npm_names_and_nuget_names():
    assert split_key("npm:@scope/tool@1.2.3") == ("npm", "@scope/tool", "1.2.3")
    assert split_key("NuGet:AutoMapper@9.0.0") == ("NuGet", "AutoMapper", "9.0.0")


def test_merge_keeps_each_finding_once_across_lockfiles():
    first = Verdict(vulnerabilities=[vulnerability("NuGet:A@1", "CVE-1")], too_new=[too_new("NuGet:B@2")])
    second = Verdict(
        vulnerabilities=[vulnerability("NuGet:A@1", "CVE-1"), vulnerability("NuGet:A@1", "CVE-2")],
        too_new=[too_new("NuGet:B@2")],
        unknown_age=[{"package": "NuGet:C@3", "reason": "none"}],
    )

    merged = merge([first, second])

    assert [v["id"] for v in merged.vulnerabilities] == ["CVE-1", "CVE-2"]
    assert len(merged.too_new) == 1
    assert blocked_packages(merged) == ["NuGet:A@1", "NuGet:B@2", "NuGet:C@3"]


@pytest.mark.parametrize("published", ["2026-12-08T23:59:00+00:00", "2026-12-08T00:00:00Z"])
def test_clear_date_is_the_publish_day_plus_the_minimum_age(published):
    assert clear_dates(Verdict(too_new=[too_new("p", published)]), 7) == {"p": "2026-12-15"}


def test_each_version_gets_one_line_with_its_problem_and_fix():
    verdict = Verdict(
        vulnerabilities=[
            vulnerability("NuGet:AutoMapper@9.0.0", "CVE-1"),
            vulnerability("NuGet:AutoMapper@9.0.0", "CVE-2", "critical"),
            vulnerability("NuGet:NoFix@1.0.0", "CVE-3"),
        ],
        too_new=[too_new("NuGet:Http@2.3.15")],
        unknown_age=[{"package": "NuGet:Undated@1.0.0", "reason": "none"}],
    )
    upgrades = {"NuGet:AutoMapper@9.0.0": {"to": "15.1.4", "kind": "major", "clears": None}}

    text = text_of(verdict, upgrades)

    assert text.splitlines()[0] == "BLOCKED: 4 package versions."
    assert "AutoMapper 9.0.0  2 critical vulnerabilities  ->  15.1.4 (major)" in text
    assert "NoFix 1.0.0       1 high vulnerability        ->  ignore only" in text
    assert "Http 2.3.15       too new                     ->  same version, from 2026-12-15" in text
    assert "Undated 1.0.0     no release date             ->  ignore only" in text


def test_a_fix_that_is_not_out_yet_says_from_when():
    verdict = Verdict(vulnerabilities=[vulnerability("npm:lib@1.2.0", "GHSA-1")])
    upgrades = {"npm:lib@1.2.0": {"to": "1.4.0", "kind": "minor", "clears": "2026-12-15"}}

    assert "->  1.4.0 (minor), from 2026-12-15" in text_of(verdict, upgrades)


def test_three_ways_out_name_the_exact_command_to_type():
    verdict = Verdict(
        vulnerabilities=[vulnerability("NuGet:A@1", "CVE-1")],
        too_new=[too_new("NuGet:B@2")],
    )
    upgrades = {"NuGet:A@1": {"to": "2", "kind": "major", "clears": None}}

    lines = text_of(verdict, upgrades).splitlines()

    assert "Ways out:" in lines
    assert "  1. Bump: move each one with a version to the version shown, then restore again." in lines
    assert "  2. Ignore (this branch only): /safe-install-ignore NuGet:A@1 NuGet:B@2" in lines
    assert "  3. Wait: 1 clears by itself by 2026-12-15." in lines


def test_options_that_do_not_apply_are_left_out():
    text = text_of(Verdict(unknown_age=[{"package": "NuGet:C@3", "reason": "none"}]))

    assert "Bump" not in text and "Wait" not in text
    assert "  1. Ignore (this branch only): /safe-install-ignore NuGet:C@3" in text


def test_malware_offers_only_a_revert():
    verdict = Verdict(
        malware=[{"package": "npm:x@1", "id": "MAL-1", "title": "bad"}],
        unknown_age=[{"package": "npm:y@1", "reason": "none"}],
    )

    text = text_of(verdict)

    assert text.splitlines()[2].strip().startswith("x 1")
    assert "Revert the change that brought in the malware" in text
    assert "/safe-install-ignore" not in text
    assert ignorable(verdict) == ["npm:y@1"]


def test_the_list_is_never_cut():
    verdict = Verdict(unknown_age=[{"package": f"NuGet:P{n}@1", "reason": "none"} for n in range(30)])

    text = text_of(verdict)

    assert "P29 1" in text and "more" not in text


def test_bump_is_not_offered_when_every_fix_is_still_too_new():
    verdict = Verdict(vulnerabilities=[vulnerability("npm:lib@1.2.0", "GHSA-1")])
    upgrades = {"npm:lib@1.2.0": {"to": "1.4.0", "kind": "minor", "clears": "2026-12-15"}}

    assert "Bump" not in text_of(verdict, upgrades)
