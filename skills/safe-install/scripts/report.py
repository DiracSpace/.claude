"""A blocked package check, said briefly: what is wrong with each version, and three ways out.

A solution restore writes one lockfile per project, and the same finding shows up in each. `merge`
folds the verdicts into one, and `render` writes the short report the user reads.
"""

from collections.abc import Iterable
from datetime import date, datetime, timedelta

from package_guard import Verdict
from sources import SEVERITIES

IGNORE_COMMAND = "/safe-install-ignore"


def split_key(key: str) -> tuple[str, str, str]:
    """`NuGet:Name@1.2.3` is ("NuGet", "Name", "1.2.3")."""
    ecosystem, _, rest = key.partition(":")
    name, _, version = rest.rpartition("@")
    return ecosystem, name, version


def merge(verdicts: Iterable[Verdict]) -> Verdict:
    """One verdict holding every finding once, however many lockfiles reported it."""
    merged = Verdict()
    seen: set[tuple] = set()

    def add(target: list, finding, *key: str) -> None:
        if (id(target), *key) not in seen:
            seen.add((id(target), *key))
            target.append(finding)

    for verdict in verdicts:
        merged.checked += verdict.checked
        merged.error = merged.error or verdict.error
        merged.sources += [s for s in verdict.sources if s not in merged.sources]
        for finding in verdict.malware:
            add(merged.malware, finding, finding["package"], finding["id"])
        for finding in verdict.vulnerabilities:
            add(merged.vulnerabilities, finding, finding["package"], finding["id"])
        for finding in verdict.too_new:
            add(merged.too_new, finding, finding["package"])
        for finding in verdict.unknown_age:
            add(merged.unknown_age, finding, finding["package"])
        for key in verdict.unverifiable:
            add(merged.unverifiable, key, key)
    return merged


def clears_on(finding: dict, minimum_age_days: int) -> date:
    """The day a too-new version reaches the minimum age."""
    return (datetime.fromisoformat(finding["published"]) + timedelta(days=minimum_age_days)).date()


def clear_dates(verdict: Verdict, minimum_age_days: int) -> dict[str, str]:
    return {f["package"]: clears_on(f, minimum_age_days).isoformat() for f in verdict.too_new}


def blocked_packages(verdict: Verdict) -> list[str]:
    keys = {f["package"] for f in [*verdict.malware, *verdict.vulnerabilities, *verdict.too_new, *verdict.unknown_age]}
    return sorted(keys | set(verdict.unverifiable))


def ignorable(verdict: Verdict) -> list[str]:
    """Every blocked version that is not malware, and so can be ignored by the user."""
    return sorted(set(blocked_packages(verdict)) - {f["package"] for f in verdict.malware})


def rows(verdict: Verdict, upgrades: dict[str, dict], minimum_age_days: int) -> list[tuple[str, str, str]]:
    """One (version, problem, fix) row per blocked version, malware first."""
    problems: dict[str, str] = {}
    for finding in verdict.malware:
        problems[finding["package"]] = "malware"
    counts: dict[str, list[str]] = {}
    for finding in verdict.vulnerabilities:
        counts.setdefault(finding["package"], []).append(finding["severity"])
    for key, severities in counts.items():
        worst = max(severities, key=SEVERITIES.index)
        noun = "vulnerability" if len(severities) == 1 else "vulnerabilities"
        problems.setdefault(key, f"{len(severities)} {worst} {noun}")
    for finding in verdict.too_new:
        problems.setdefault(finding["package"], "too new")
    for finding in verdict.unknown_age:
        problems.setdefault(finding["package"], "no release date")
    for key in verdict.unverifiable:
        problems.setdefault(key, "not from the public registry")
    clears = clear_dates(verdict, minimum_age_days)
    result = []
    for key in sorted(problems, key=lambda k: (problems[k] != "malware", k)):
        _, name, version = split_key(key)
        upgrade = upgrades.get(key)
        if problems[key] == "malware":
            fix = "revert"
        elif upgrade and upgrade["clears"]:
            fix = f"{upgrade['to']} ({upgrade['kind']}), from {upgrade['clears']}"
        elif upgrade:
            fix = f"{upgrade['to']} ({upgrade['kind']})"
        elif key in clears:
            fix = f"same version, from {clears[key]}"
        else:
            fix = "ignore only"
        result.append((f"{name} {version}", problems[key], fix))
    return result


def render(
    verdict: Verdict,
    *,
    minimum_age_days: int,
    upgrades: dict[str, dict] | None = None,
) -> str:
    """The report: one line per version, then up to three ways out."""
    upgrades = upgrades or {}
    table = rows(verdict, upgrades, minimum_age_days)
    width = max((len(version) for version, _, _ in table), default=0)
    problem_width = max((len(problem) for _, problem, _ in table), default=0)
    count = len(table)
    lines = [f"BLOCKED: {count} package version{'s' if count != 1 else ''}."]
    lines += ["", *(f"  {v.ljust(width)}  {p.ljust(problem_width)}  ->  {fix}" for v, p, fix in table)]
    if verdict.error:
        lines += ["", f"Not checked: {verdict.error}"]
    if verdict.malware:
        lines += ["", "Revert the change that brought in the malware. Nothing ignores it."]
        return "\n".join(lines)
    options = []
    if any(not upgrade["clears"] for upgrade in upgrades.values()):
        options.append("Bump: move each one with a version to the version shown, then restore again.")
    to_ignore = ignorable(verdict)
    options.append(f"Ignore (this branch only): {IGNORE_COMMAND} {' '.join(to_ignore)}")
    waiting = {f["package"] for f in verdict.too_new}
    if waiting:
        latest = max(clear_dates(verdict, minimum_age_days).values())
        options.append(f"Wait: {len(waiting)} clear{'s' if len(waiting) == 1 else ''} by itself by {latest}.")
    lines += ["", "Ways out:", *(f"  {n}. {text}" for n, text in enumerate(options, 1))]
    return "\n".join(lines)


def build_record(
    verdict: Verdict, lockfiles: Iterable[object], upgrades: dict[str, dict], *, minimum_age_days: int, now: datetime
) -> dict:
    """What `last-verdict.json` holds: the findings, how to fix them, and the report the user reads."""
    return {
        "checked_at": now.isoformat(),
        "lockfiles": [str(path) for path in lockfiles],
        "packages": blocked_packages(verdict),
        "clears_on": clear_dates(verdict, minimum_age_days),
        "upgrades": upgrades,
        "verdict": verdict.to_json(),
        "report": render(verdict, minimum_age_days=minimum_age_days, upgrades=upgrades),
    }
