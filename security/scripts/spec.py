# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
"""Paths and checks for patch specs. A spec is the plain-English file the user approves before anything is patched.

    path <world> <CVE>       print the folder `<root>/patches/<world>/<CVE>/`, creating it
    approve SPEC             record the user's yes as 'Approved: yes, <today>' in the Approval section
    check [--approved] SPEC  the spec has every section and holds no address, hostname or secret; with --approved,
                             it also carries the user's approval line

Specs live outside every repository, in `<root>/patches/`, where `<root>` is $CLAUDE_WORKSPACE_ROOT (default
~/Documents). They hold minimal facts only: versions, package names, port numbers, firewall posture.
"""

import argparse
import os
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

ROOT_VARIABLE = "CLAUDE_WORKSPACE_ROOT"
PATCH_FOLDER = "patches"
WORLDS = ("constelutions", "edwire", "personal")
CVE_PATTERN = re.compile(r"^CVE-\d{4}-\d{4,7}$")
SECTIONS = (
    "Summary",
    "Are we vulnerable",
    "Where attacks would come from",
    "What we will change",
    "What could go wrong",
    "How to undo it",
    "Approval",
)
APPROVAL_LINE = re.compile(r"^Approved:\s*yes\b.*\d{4}-\d{2}-\d{2}", re.MULTILINE | re.IGNORECASE)
# Things a spec must not carry: addresses, tailnet names, secret-looking assignments.
FORBIDDEN = (
    ("an IPv4 address", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
    ("an IPv6 address", re.compile(r"\b(?:[0-9a-f]{1,4}:){4,7}[0-9a-f]{1,4}\b", re.IGNORECASE)),
    ("a tailnet name", re.compile(r"\.ts\.net\b|\.tailscale\.net\b", re.IGNORECASE)),
    ("a secret", re.compile(r"\b(?:password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S+", re.IGNORECASE)),
)
# Version numbers such as 6.12.118.1 look like addresses; allow a dotted quad only when the spec says it is a version.
VERSION_CONTEXT = re.compile(r"(?:version|kernel|release|package|fixed in|before|since)[^\n]{0,40}$", re.IGNORECASE)


def workspace_root(environ: Mapping[str, str]) -> Path:
    configured: str = environ.get(ROOT_VARIABLE, "").strip()
    return Path(configured).expanduser() if configured else Path.home() / "Documents"


def patch_folder(world: str, cve: str, environ: Mapping[str, str]) -> Path:
    if world not in WORLDS:
        raise ValueError(f"unknown world {world!r} (known: {', '.join(WORLDS)})")
    if not CVE_PATTERN.match(cve):
        raise ValueError(f"{cve!r} is not a CVE id such as CVE-2026-1234")
    return workspace_root(environ) / PATCH_FOLDER / world / cve


def problems_in(text: str, *, approved: bool) -> list[str]:
    problems: list[str] = []
    for section in SECTIONS:
        if not re.search(rf"^#+\s*{re.escape(section)}\s*$", text, re.MULTILINE | re.IGNORECASE):
            problems.append(f"missing the section '{section}'")
    for line in text.splitlines():
        for label, pattern in FORBIDDEN:
            match = pattern.search(line)
            if match is None:
                continue
            if label == "an IPv4 address" and VERSION_CONTEXT.search(line[: match.start()]):
                continue
            problems.append(f"holds {label}: {line.strip()[:80]!r}")
    if approved and not APPROVAL_LINE.search(text):
        problems.append("no approval line: the user's yes is recorded as 'Approved: yes, YYYY-MM-DD'")
    return problems


def approve(text: str) -> str:
    """The spec with its approval line set to today. Run only after the user said yes to this spec."""
    line: str = f"Approved: yes, {date.today().isoformat()}"
    if re.search(r"^Approved:.*$", text, re.MULTILINE | re.IGNORECASE):
        return re.sub(r"^Approved:.*$", line, text, count=1, flags=re.MULTILINE | re.IGNORECASE)
    if not re.search(r"^#+\s*Approval\s*$", text, re.MULTILINE | re.IGNORECASE):
        raise ValueError("the spec has no Approval section")
    return re.sub(r"(^#+\s*Approval\s*$)", rf"\1\n\n{line}", text, count=1, flags=re.MULTILINE | re.IGNORECASE)


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spec.py", description=__doc__.splitlines()[0])
    verbs = parser.add_subparsers(dest="verb", required=True)
    where = verbs.add_parser("path")
    where.add_argument("world")
    where.add_argument("cve")
    accept = verbs.add_parser("approve")
    accept.add_argument("spec")
    check = verbs.add_parser("check")
    check.add_argument("spec")
    check.add_argument("--approved", action="store_true")
    options = parser.parse_args(sys.argv[1:] if arguments is None else arguments)
    try:
        if options.verb == "path":
            folder: Path = patch_folder(options.world, options.cve, os.environ)
            folder.mkdir(parents=True, exist_ok=True)
            print(folder)
            return 0
        if options.verb == "approve":
            target = Path(options.spec)
            target.write_text(approve(target.read_text(encoding="utf-8")), encoding="utf-8")
            print(f"approved: {target}")
            return 0
        found: list[str] = problems_in(Path(options.spec).read_text(encoding="utf-8"), approved=options.approved)
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print("\n".join(found) if found else "ok")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
