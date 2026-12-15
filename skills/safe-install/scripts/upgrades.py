"""The nearest version of a vulnerable package that passes the check, found through OSV."""

import re
import urllib.parse
from datetime import datetime, timedelta

from lockfiles import Package
from package_guard import EXIT_PASSED, Verdict, run_check
from report import clears_on, split_key
from sources import OSV_VULN_URL, Opener, Sleep, SourceError, http_json
from store import Store, package_stamp_key, write_json

CANDIDATES = 3
# OSV also lists git commits as range events; only these range types hold package versions.
VERSION_RANGES = {"ECOSYSTEM", "SEMVER"}


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version.split("-")[0]))


def bump_kind(current: str, target: str) -> str:
    old, new = version_key(current), version_key(target)
    if old[:1] != new[:1]:
        return "major"
    return "minor" if old[:2] != new[:2] else "patch"


def fixed_versions(vuln_id: str, name: str, *, store: Store, opener: Opener, sleep: Sleep, now: datetime) -> list[str]:
    """The versions OSV says fix the advisory for this package; empty when OSV does not know it.

    The answer is kept for `stamp_ttl_hours`, so a blocked check repeated within the day sends nothing.
    """
    cache = store.read_cache(store.fixed_path)
    key = f"{vuln_id}|{name.lower()}"
    ttl = timedelta(hours=store.load_config().stamp_ttl_hours)
    cached = cache.get(key)
    if isinstance(cached, dict) and timedelta(0) <= now - datetime.fromisoformat(cached["at"]) <= ttl:
        return cached["fixed"]
    try:
        record = http_json(OSV_VULN_URL.format(id=urllib.parse.quote(vuln_id)), opener=opener, sleep=sleep)
    except SourceError:
        return []
    if not isinstance(record, dict):
        return []
    fixed = []
    for affected in record.get("affected", []):
        if str(affected.get("package", {}).get("name", "")).lower() != name.lower():
            continue
        for range_ in affected.get("ranges", []):
            if range_.get("type", "ECOSYSTEM") in VERSION_RANGES:
                fixed += [str(e["fixed"]) for e in range_.get("events", []) if "fixed" in e]
    cache[key] = {"at": now.isoformat(), "fixed": fixed}
    write_json(store.fixed_path, cache)
    return fixed


def suggest(
    vulnerabilities: list[dict], *, store: Store, opener: Opener, sleep: Sleep, now: datetime
) -> dict[str, dict]:
    """For each vulnerable version, the lowest fixed version that passes the check, or the lowest that only waits.

    The answer is `{"to": version, "kind": "major"|"minor"|"patch", "clears": "YYYY-MM-DD" | None}`. A version
    with no fix on record, or none that passes, has no entry.
    """
    by_package: dict[str, set[str]] = {}
    for finding in vulnerabilities:
        by_package.setdefault(finding["package"], set()).add(finding["id"])
    minimum_age = store.load_config().minimum_release_age_days
    found = {}
    for key, ids in sorted(by_package.items()):
        ecosystem, name, current = split_key(key)
        fixed = {
            v
            for vuln_id in ids
            for v in fixed_versions(vuln_id, name, store=store, opener=opener, sleep=sleep, now=now)
        }
        ahead = sorted(
            (v for v in fixed if version_key(v) > version_key(current) and ("-" in v) <= ("-" in current)),
            key=version_key,
        )
        pending = None
        for candidate in ahead[:CANDIDATES]:
            package = Package(ecosystem, name, candidate)
            if store.has_valid_stamp(package_stamp_key(package), now, store.load_config().stamp_ttl_hours):
                found[key] = {"to": candidate, "kind": bump_kind(current, candidate), "clears": None}
                break
            verdict, code = run_check(
                [package], package_stamp_key(package), package.key, store=store, opener=opener, sleep=sleep, now=now
            )
            if code == EXIT_PASSED:
                found[key] = {"to": candidate, "kind": bump_kind(current, candidate), "clears": None}
                break
            if pending is None and only_too_new(verdict):
                pending = {
                    "to": candidate,
                    "kind": bump_kind(current, candidate),
                    "clears": clears_on(verdict.too_new[0], minimum_age).isoformat(),
                }
        else:
            if pending:
                found[key] = pending
    return found


def only_too_new(verdict: Verdict) -> bool:
    return bool(verdict.too_new) and not (
        verdict.error or verdict.malware or verdict.vulnerabilities or verdict.unknown_age or verdict.unverifiable
    )
