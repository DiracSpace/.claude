# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Where to look for a CVE, by distribution family.

trackers <CVE> --family debian|arch [--kernel]   the tracker URLs to read, as JSON
extract [FILE]                                   every CVE id in FILE (or stdin), one per line, in order
"""

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

SOURCES = Path(__file__).resolve().parents[1] / "sources"
CVE_PATTERN = re.compile(r"\bCVE-\d{4}-\d{4,7}\b", re.IGNORECASE)
FAMILIES = ("debian", "arch")


def extract_cves(text: str) -> list[str]:
    """CVE ids in order of first appearance, upper-cased, without repeats."""
    seen: dict[str, None] = {}
    for found in CVE_PATTERN.findall(text):
        seen.setdefault(found.upper())
    return list(seen)


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((SOURCES / f"{name}.json").read_text(encoding="utf-8"))
    return data


def trackers(cve: str, family: str, *, kernel: bool) -> list[dict[str, str]]:
    if not CVE_PATTERN.fullmatch(cve):
        raise ValueError(f"{cve!r} is not a CVE id")
    if family not in FAMILIES:
        raise ValueError(f"unknown family {family!r} (known: {', '.join(FAMILIES)})")
    names: list[str] = [family, *(["kernel"] if kernel else []), "general"]
    found: list[dict[str, str]] = []
    for name in names:
        for tracker in load(name)["trackers"]:
            found.append({**tracker, "url": tracker["url"].format(cve=cve.upper()), "source": name})
    return found


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cve_sources.py", description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest="verb", required=True)
    listing = verbs.add_parser("trackers")
    listing.add_argument("cve")
    listing.add_argument("--family", required=True, choices=FAMILIES)
    listing.add_argument("--kernel", action="store_true", help="the CVE is in the Linux kernel")
    pull = verbs.add_parser("extract")
    pull.add_argument("file", nargs="?")
    options = parser.parse_args(sys.argv[1:] if arguments is None else arguments)
    if options.verb == "extract":
        text: str = Path(options.file).read_text(encoding="utf-8") if options.file else sys.stdin.read()
        print("\n".join(extract_cves(text)))
        return 0
    try:
        print(json.dumps(trackers(options.cve, options.family, kernel=options.kernel), indent=2))
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
