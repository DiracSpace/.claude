#!/usr/bin/env python3
"""Replace string literals that name a symbol with `nameof(...)` (CA1507).

`new ValidationFailure("Schema", message)` -> `new ValidationFailure(nameof(Schema), message)`

Diagnostic-driven, like fix-ca1727.py: CA1507 reports the line and column of the
literal and quotes its contents in the message ("Use nameof in place of string
literal 'Schema'"), so the script never guesses which strings name a symbol. It
reads the literal at the reported position and only rewrites it when the source
there is exactly a plain `"<that name>"`. The compiler has already checked that
`nameof(<name>)` binds at that site, because that is the condition CA1507 reports.

The value of the expression does not change: `nameof(Schema)` evaluates to the
same "Schema" at compile time. A later rename of the symbol now carries the
argument with it, which is the point of the rule.

Skipped and reported: a site whose source at the reported column is not a plain
regular literal of that name (verbatim, raw and interpolated literals, and
escaped contents).

Usage:
    uv run --no-project fix-ca1507.py --solution src/Foo.slnx [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): warning CA1507: "
    r"Use nameof in place of string literal '(?P<name>[^']+)'",
    re.MULTILINE,
)


def offset(text, line, col):
    """Walk real newlines: splitlines()+1 under-counts by one char per CRLF line."""
    i = 0
    for _ in range(line - 1):
        i = text.index("\n", i) + 1
    return i + col - 1


def build(solution):
    r = subprocess.run(
        ["dotnet", "build", solution, "--no-restore", "--no-incremental", "-v", "q", "-nologo"],
        capture_output=True, text=True, check=True
    )
    return r.stdout + r.stderr


def parse_diagnostics(output):
    """-> {resolved path: [(line, col, name), ...]} deduped, bottom-up."""
    sites = {}
    for m in DIAG.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")), m.group("name"))
        )
    return {f: sorted(s, reverse=True) for f, s in sites.items()}


def replace_literal(text, line, col, name):
    """-> rewritten text, or None when the source at the site is not a plain `"name"`."""
    start = offset(text, line, col)
    literal = f'"{name}"'
    if text[start : start + len(literal)] != literal:
        return None
    if text[max(0, start - 1) : start] in ("@", "$"):  # verbatim or interpolated
        return None
    return text[:start] + f"nameof({name})" + text[start + len(literal) :]


def fix_file(text, entries, name):
    replaced, notes = 0, []
    for line, col, symbol in entries:  # bottom-up: earlier offsets stay valid
        rewritten = replace_literal(text, line, col, symbol)
        if rewritten is None:
            notes.append(f"  SKIP {name}:{line} -- not a plain \"{symbol}\" literal at the reported column")
            continue
        text = rewritten
        replaced += 1
    return text, replaced, notes


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to build and scan")
    ap.add_argument("--skip-tests", action="store_true", help="leave test projects untouched")
    ap.add_argument("--dry-run", action="store_true", help="report planned changes, write nothing")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1

    print(f"Building {solution.name} ...")
    diagnostics = parse_diagnostics(build(str(solution)))
    if not diagnostics:
        print("No CA1507 diagnostics.")
        return 0

    is_test = re.compile(r"Tests?\b")
    total = skipped = 0
    changed = []

    for path, entries in sorted(diagnostics.items()):
        if args.skip_tests and is_test.search(str(path)):
            skipped += len(entries)
            continue

        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")  # preserve it; else every file's line 1 churns
        text = original = raw.decode("utf-8-sig")

        text, replaced, notes = fix_file(text, entries, path.name)
        for n in notes:
            print(n)
        skipped += len(notes)
        total += replaced

        if text != original:
            changed.append(f"{path.name}  ({replaced} literal(s))")
            if not args.dry_run:
                path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))

    for c in changed:
        print(f"  {'WOULD FIX' if args.dry_run else 'FIXED'} {c}")
    verb = "Would replace" if args.dry_run else "Replaced"
    print(f"\n{verb}: {total} literal(s) with nameof   Skipped: {skipped}")
    if args.skip_tests:
        print("Test projects were excluded by --skip-tests.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
