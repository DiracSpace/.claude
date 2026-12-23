# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Check a lockfile, or one exact package version, before installing it.

    check <lockfile> [--allow eco:name@version ...]
    check-package <ecosystem> <name> <version> [--allow eco:name@version ...]
    trust <ecosystem> <name> --reason TEXT [--version V] [--expires YYYY-MM-DD] [--private]
    setup [--settings PATH]      once per machine: register the hook, mirror the cooldown into pnpm

Lockfiles: pnpm-lock.yaml, uv.lock, pubspec.lock, packages.lock.json, obj/project.assets.json.
Ecosystems: npm, PyPI, Pub, NuGet, PSGallery.

A package blocks the install when:

- an advisory marks it as malware. Nothing waives this, not --allow and not trust;
- it has a vulnerability at or above `block_vulnerabilities_at` (default high);
- it was published less than `minimum_release_age_days` ago (default 7), or its publish
  time cannot be read;
- it does not come from its public registry (git, tarball, path), so nothing can vouch for it.

`--allow eco:name@version` waives the last three for that exact version, for this run only.
A trusted package (see store.py) skips the release-age and registry checks for good.

A passing check writes a stamp: the lockfile's hash, or the package version, with the time.
The install gate hook lets the frozen install through while the stamp is fresh.

Output: the verdict as JSON on stdout and, with --output, in a file. Exit codes:

    0  passed; the stamp was written
    1  blocked; the JSON lists why
    2  bad input: unknown lockfile or ecosystem, unreadable file, invalid config
    3  no advisory database could be reached; blocked, because nothing was checked
"""

import argparse
import json
import os
import sys
import time
import urllib.request
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from lockfiles import (
    NPM,
    NUGET,
    PUBLIC_NUGET_FEED,
    LockfileError,
    Package,
    canonical_ecosystem,
    default_user_nuget_config,
    nuget_feeds,
    read_lockfile,
)
from machine_setup import (
    DEFAULT_SETTINGS,
    Runner,
    apply_nuget_sources,
    apply_pnpm_cooldown,
    hook_command,
    register_hook,
    run_command,
)
from sources import SEVERITIES, Opener, Sleep, SourceError, public_nuget_names, published_dates, scan
from store import (
    DEFAULT_HOME,
    Config,
    ConfigError,
    Store,
    TrustEntry,
    check_trust_pattern,
    lockfile_stamp_key,
    package_stamp_key,
    write_json,
)

EXIT_PASSED = 0
EXIT_BLOCKED = 1
EXIT_BAD_INPUT = 2
EXIT_UNREACHABLE = 3
RECENT_RELEASE_DAYS = 30


@dataclass
class Verdict:
    checked: int = 0
    sources: list[str] = field(default_factory=list)
    malware: list[dict] = field(default_factory=list)
    vulnerabilities: list[dict] = field(default_factory=list)
    too_new: list[dict] = field(default_factory=list)
    unknown_age: list[dict] = field(default_factory=list)
    unverifiable: list[str] = field(default_factory=list)
    waived: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    served_by: dict[str, str] = field(default_factory=dict)
    error: str | None = None

    @property
    def blocked(self) -> bool:
        return bool(
            self.error or self.malware or self.vulnerabilities or self.too_new or self.unknown_age or self.unverifiable
        )

    def to_json(self) -> dict:
        body = {
            "verdict": "blocked" if self.blocked else "passed",
            "checked": self.checked,
            "sources": self.sources,
            "malware": self.malware,
            "vulnerabilities": self.vulnerabilities,
            "too_new": self.too_new,
            "unknown_age": self.unknown_age,
            "unverifiable": self.unverifiable,
            "waived": self.waived,
            "warnings": self.warnings,
            "served_by": self.served_by,
        }
        if self.error:
            body["error"] = self.error
        return body


def blocks(severity: str, threshold: str) -> bool:
    if threshold == "never" or severity == "unknown":
        return False
    return SEVERITIES.index(severity) >= SEVERITIES.index(threshold)


def parse_allow(values: Sequence[str]) -> set[str]:
    allowed = set()
    for value in values:
        ecosystem, colon, spec = value.partition(":")
        at = spec.rfind("@")
        if not colon or at <= 0:
            raise LockfileError(f"--allow takes ecosystem:name@version, for example npm:left-pad@1.3.0; got {value!r}")
        allowed.add(Package(canonical_ecosystem(ecosystem), spec[:at], spec[at + 1 :]).key.lower())
    return allowed


def evaluate(
    packages: list[Package],
    config: Config,
    allowed: set[str],
    *,
    opener: Opener,
    sleep: Sleep,
    now: datetime,
    store: Store,
    malware_only: bool = False,
    feeds: Sequence[str] = (PUBLIC_NUGET_FEED,),
) -> Verdict:
    """Judge the packages. `malware_only` keeps the malware scan and drops every other check."""
    verdict = Verdict(checked=len(packages))
    today = now.date()
    trust = {p.key: config.trust_for(p, today) for p in packages}

    def waive(package: Package, reason: str, *, by_trust: bool = True) -> bool:
        """Waive one check for the package, through its trust entry or --allow, and record who waived it."""
        entry = trust[package.key]
        if by_trust and entry is not None:
            verdict.waived.append({"package": package.key, "check": reason, "by": f"trusted: {entry.reason}"})
            return True
        if package.key.lower() in allowed:
            verdict.waived.append({"package": package.key, "check": reason, "by": "--allow"})
            return True
        return False

    private = {p.key for p in packages if (entry := trust[p.key]) is not None and entry.private}
    if private:
        verdict.warnings.append(f"{len(private)} private trusted package(s) were not sent anywhere and not checked")
    public = [p for p in packages if p.key not in private]
    if not malware_only:
        verdict.unverifiable = [p.key for p in public if not p.registry and not waive(p, "registry source")]
    registry = [p for p in public if p.registry]
    private_feed: set[str] = set()
    index_cache: dict = {}
    nuget = [p for p in registry if p.ecosystem == NUGET]
    if nuget and set(feeds) != {PUBLIC_NUGET_FEED}:
        known = public_nuget_names(nuget, opener=opener, sleep=sleep, index_cache=index_cache)
        private_feed = {p.key for p in nuget if p.key not in known}
    scannable = [p for p in registry if p.key not in private_feed]

    vuln_cache = store.read_cache(store.vulns_path)
    try:
        result = scan(scannable, opener=opener, sleep=sleep, vuln_cache=vuln_cache) if scannable else None
    except SourceError as error:
        verdict.error = str(error)
        return verdict
    finally:
        write_json(store.vulns_path, vuln_cache)
    if result is not None:
        verdict.sources = result.sources
        verdict.warnings += result.notes
        for finding in result.findings:
            if finding.kind == "malware":
                verdict.malware.append(finding.to_json())
            elif malware_only:
                continue
            elif not blocks(finding.severity, config.block_vulnerabilities_at):
                verdict.warnings.append(f"{finding.package.key}: {finding.id} ({finding.severity}) {finding.title}")
            elif not waive(finding.package, f"vulnerability {finding.id}", by_trust=False):
                verdict.vulnerabilities.append(finding.to_json())

    if malware_only:
        return verdict
    minimum_age = timedelta(days=config.minimum_release_age_days)
    needs_date = [p for p in registry if trust[p.key] is None]
    if result is not None and config.minimum_release_age_days <= RECENT_RELEASE_DAYS:
        needs_date = [p for p in needs_date if result.recent.get(p.key, True)]
    published_cache = store.read_cache(store.published_path)
    try:
        dates, errors = published_dates(
            needs_date,
            opener=opener,
            sleep=sleep,
            cache=published_cache,
            feeds=feeds,
            served_by=verdict.served_by,
            index_cache=index_cache,
        )
    finally:
        write_json(store.published_path, published_cache)
    for key in sorted(private_feed):
        host = verdict.served_by.get(key, "a private feed")
        verdict.warnings.append(
            f"{key}: not on the public registry, so served only by {host}: no malware or CVE check was possible"
        )
    for package in needs_date:
        moment = dates.get(package.key)
        if moment is None:
            reason = errors.get(package.key, "the registry lists no publish time for this version")
            if not waive(package, "release age"):
                verdict.unknown_age.append({"package": package.key, "reason": reason})
        elif now - moment < minimum_age and not waive(package, "release age"):
            age_days = round((now - moment).total_seconds() / 86400, 1)
            verdict.too_new.append({"package": package.key, "published": moment.isoformat(), "age_days": age_days})
    return verdict


def run_check(
    packages: list[Package],
    stamp_key: str,
    label: str,
    *,
    store: Store,
    allowed: Iterable[str] = (),
    opener: Opener = urllib.request.urlopen,
    sleep: Sleep = time.sleep,
    now: datetime | None = None,
    malware_only: bool = False,
    feeds: Sequence[str] | None = None,
) -> tuple[Verdict, int]:
    """Evaluate the packages, write the stamp when they pass, and return the verdict and exit code.

    `feeds` are the NuGet feeds to ask; by default those of the nuget.config files that apply to the working folder,
    and a nuget.config that cannot be read raises `LockfileError`. A malware-only check asks no feed.
    """
    now = now or datetime.now(UTC)
    if feeds is None:
        needs_feeds = not malware_only and has_nuget(packages)
        feeds = nuget_feeds(Path.cwd() / "packages.lock.json") if needs_feeds else (PUBLIC_NUGET_FEED,)
    config = store.load_config()
    verdict = evaluate(
        packages,
        config,
        set(allowed),
        opener=opener,
        sleep=sleep,
        now=now,
        store=store,
        malware_only=malware_only,
        feeds=feeds,
    )
    if verdict.error:
        return verdict, EXIT_UNREACHABLE
    if verdict.blocked:
        if not malware_only:
            store.write_failure(stamp_key, now, label)
        return verdict, EXIT_BLOCKED
    store.write_stamp(stamp_key, now, label)
    return verdict, EXIT_PASSED


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--home", type=Path, default=DEFAULT_HOME, help="state folder (default ~/.package-guard)")
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="check every package a lockfile pins")
    check.add_argument("lockfile", type=Path)
    check.add_argument("--allow", action="append", default=[], metavar="ECO:NAME@VERSION")
    check.add_argument("--output", type=Path)

    single = commands.add_parser("check-package", help="check one exact package version")
    single.add_argument("ecosystem")
    single.add_argument("name")
    single.add_argument("version")
    single.add_argument("--allow", action="append", default=[], metavar="ECO:NAME@VERSION")
    single.add_argument("--output", type=Path)

    trust = commands.add_parser("trust", help="add a package, or a name pattern, to the trusted list")
    trust.add_argument("ecosystem")
    trust.add_argument("name", help="a package name or a pattern such as @me/*")
    trust.add_argument("--reason", required=True)
    trust.add_argument("--version")
    trust.add_argument("--expires", type=date.fromisoformat, metavar="YYYY-MM-DD")
    trust.add_argument("--private", action="store_true", help="never send this name anywhere; it is not checked")

    setup = commands.add_parser("setup", help="register the install gate hook and set pnpm's cooldown")
    setup.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS, help="default ~/.claude/settings.json")
    setup.add_argument("--nuget-sources", type=Path, help="NuGet sources template; default <home>/nuget-sources.json")
    setup.add_argument("--nuget-config", type=Path, help="user nuget.config to merge into; default the machine's")
    return parser.parse_args(argv)


def emit(body: dict, output: Path | None) -> None:
    text = json.dumps(body, indent=2)
    print(text)
    if output:
        output.write_text(text + "\n", encoding="utf-8")


def has_nuget(packages: list[Package]) -> bool:
    return any(package.ecosystem == NUGET for package in packages)


def lockfile_feeds(lockfile: Path, packages: list[Package]) -> list[str] | None:
    """The NuGet feeds of the project a lockfile belongs to, or None when it pins no NuGet package."""
    return nuget_feeds(lockfile) if has_nuget(packages) else None


def main(
    argv: Sequence[str] | None = None,
    opener: Opener = urllib.request.urlopen,
    sleep: Sleep = time.sleep,
    now: datetime | None = None,
    run: Runner = run_command,
) -> int:
    args = parse_args(argv)
    store = Store(args.home)
    try:
        if args.command == "setup":
            command = hook_command()
            changed = register_hook(args.settings, command)
            pnpm = apply_pnpm_cooldown(store.load_config(), (now or datetime.now(UTC)).date(), run)
            hook = {"settings": str(args.settings), "command": command, "changed": changed}
            try:
                nuget = apply_nuget_sources(
                    args.nuget_sources or args.home / "nuget-sources.json",
                    args.nuget_config or default_user_nuget_config(),
                    os.environ,
                )
            except ConfigError as error:
                nuget = {"applied": False, "error": str(error)}
            print(json.dumps({"hook": hook, "pnpm": pnpm, "nuget": nuget}, indent=2))
            return EXIT_BAD_INPUT if "error" in nuget else EXIT_PASSED
        if args.command == "trust":
            check_trust_pattern(args.name)
            entry = TrustEntry(
                canonical_ecosystem(args.ecosystem), args.name, args.reason, args.version, args.expires, args.private
            )
            changed = store.add_trust(entry)
            body = {"trusted": entry.to_json(), "changed": changed, "config": str(store.config_path)}
            if entry.ecosystem == NPM:
                body["next"] = "run setup again so pnpm's own cooldown excludes it too"
            print(json.dumps(body))
            return EXIT_PASSED
        allowed = parse_allow(args.allow)
        if args.command == "check":
            packages = read_lockfile(args.lockfile)
            stamp_key, label = lockfile_stamp_key(args.lockfile), str(args.lockfile.resolve())
        else:
            package = Package(canonical_ecosystem(args.ecosystem), args.name, args.version)
            packages, stamp_key, label = [package], package_stamp_key(package), package.key
        feeds = lockfile_feeds(args.lockfile, packages) if args.command == "check" else None
        verdict, code = run_check(
            packages, stamp_key, label, store=store, allowed=allowed, opener=opener, sleep=sleep, now=now, feeds=feeds
        )
    except (LockfileError, ConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_BAD_INPUT
    emit(verdict.to_json(), args.output)
    return code


if __name__ == "__main__":
    sys.exit(main())
