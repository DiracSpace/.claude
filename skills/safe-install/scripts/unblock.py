# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Show the last blocked package check, and carry out the ignore the user typed.

    plan [--json]                 print the report saved by the last blocked check
    ignore PACKAGE... | --all     re-run the last check with --allow for those exact versions

`plan` changes nothing. `ignore` is what `/safe-install-ignore` runs: the user typed that command, so it
is the user's own message asking for the waiver. It refuses malware and a verdict older than
`stamp_ttl_hours`, and it ignores only the versions named, for the lockfiles the last check read.

Exit codes: 0 done, 1 something still blocks, 2 bad input or nothing to act on.
"""

import argparse
import json
import sys
import time
import urllib.request
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from lockfiles import LockfileError, read_lockfile
from package_guard import EXIT_BLOCKED, EXIT_PASSED, Verdict, lockfile_feeds, parse_allow, run_check
from report import blocked_packages, build_record, merge
from sources import Opener, Sleep
from store import DEFAULT_HOME, ConfigError, Store, lockfile_stamp_key

EXIT_BAD_INPUT = 2
TOO_OLD = "The last check is too old to act on. Run the restore again, then try again."
ELSEWHERE = "The last check was for {folder}. Run this from that project, or run the restore here first."


def is_stale(record: dict, now: datetime, ttl_hours: int) -> bool:
    return now - datetime.fromisoformat(record["checked_at"]) > timedelta(hours=ttl_hours)


def covers(record: dict, cwd: Path) -> bool:
    """Whether the working folder is the project the last check read: above, beside or below a lockfile."""
    return any(Path(path).is_relative_to(cwd) or cwd.is_relative_to(Path(path).parent) for path in record["lockfiles"])


def plan_json(record: dict) -> dict:
    verdict = record["verdict"]
    ignorable = {f["package"] for f in [*verdict["vulnerabilities"], *verdict["too_new"], *verdict["unknown_age"]]}
    return {
        "malware": [f["package"] for f in verdict["malware"]],
        "bump": {key: u["to"] for key, u in record.get("upgrades", {}).items() if not u["clears"]},
        "wait": record.get("clears_on", {}),
        "ignore": sorted(ignorable | set(verdict["unverifiable"])),
    }


def ignore(
    record: dict, packages: list[str], *, store: Store, opener: Opener, sleep: Sleep, now: datetime
) -> tuple[str, int]:
    verdict = record["verdict"]
    ignorable = set(plan_json(record)["ignore"])
    malware = {f["package"] for f in verdict["malware"]}
    named = set(packages) or ignorable
    if named & malware:
        return "Malware is never ignored: " + ", ".join(sorted(named & malware)), EXIT_BAD_INPUT
    if named - ignorable:
        return "Not in the last check: " + ", ".join(sorted(named - ignorable)), EXIT_BAD_INPUT
    allowed = parse_allow(sorted(named))
    still_blocked: list[tuple[Path, Verdict]] = []
    lockfiles = list(map(Path, record["lockfiles"]))
    for lockfile in lockfiles:
        pinned = read_lockfile(lockfile)
        result, code = run_check(
            pinned,
            lockfile_stamp_key(lockfile),
            str(lockfile),
            store=store,
            allowed=allowed,
            opener=opener,
            sleep=sleep,
            now=now,
            feeds=lockfile_feeds(lockfile, pinned),
        )
        if code != EXIT_PASSED:
            still_blocked.append((lockfile, result))
    if not still_blocked:
        store.clear_verdict()
        return f"Ignored {len(named)} version(s) for {len(lockfiles)} lockfile(s). The build can run.", EXIT_PASSED
    remaining = merge(result for _, result in still_blocked)
    upgrades = {k: u for k, u in record.get("upgrades", {}).items() if k in blocked_packages(remaining)}
    age = store.load_config().minimum_release_age_days
    saved = build_record(remaining, [path for path, _ in still_blocked], upgrades, minimum_age_days=age, now=now)
    store.write_verdict(saved)
    return saved["report"], EXIT_BLOCKED


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--home", type=Path, default=DEFAULT_HOME)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("--json", action="store_true")
    ignoring = commands.add_parser("ignore")
    ignoring.add_argument("packages", nargs="*", metavar="ECO:NAME@VERSION")
    ignoring.add_argument("--all", action="store_true", help="ignore every version in the last check but malware")
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    opener: Opener = urllib.request.urlopen,
    sleep: Sleep = time.sleep,
    now: datetime | None = None,
    cwd: Path | None = None,
) -> int:
    args = parse_args(argv)
    store = Store(args.home)
    now = now or datetime.now(UTC)
    record = store.read_verdict()
    if not record.get("verdict"):
        print("No blocked check on record. Nothing to do.")
        return EXIT_BAD_INPUT
    folder = (cwd or Path.cwd()).resolve()
    if not covers(record, folder):
        print(ELSEWHERE.format(folder=Path(record["lockfiles"][0]).parent))
        return EXIT_BAD_INPUT
    try:
        stale = is_stale(record, now, store.load_config().stamp_ttl_hours)
        if args.command == "plan":
            if args.json:
                print(json.dumps({**plan_json(record), "stale": stale}, indent=2))
            else:
                print(TOO_OLD if stale else record["report"])
            return EXIT_PASSED
        if stale:
            print(TOO_OLD)
            return EXIT_BAD_INPUT
        if not args.packages and not args.all:
            print("Name the versions to ignore, or pass --all.")
            return EXIT_BAD_INPUT
        text, code = ignore(record, args.packages, store=store, opener=opener, sleep=sleep, now=now)
    except (LockfileError, ConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_BAD_INPUT
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
