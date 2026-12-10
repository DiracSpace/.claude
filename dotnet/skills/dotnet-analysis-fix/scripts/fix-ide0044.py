#!/usr/bin/env python3
"""Add `readonly` to fields that are never reassigned (IDE0044).

Diagnostic-driven: IDE0044 reports the file, line and column of the field
IDENTIFIER, and the fix is one keyword inserted on that line.

It is not quite "insert at the start of the line", which is why this is a script
and not a sed one-liner -- `readonly` has to land after any access or storage
modifiers and immediately before the type:

    private List<Role> _roles = [];    ->  private readonly List<Role> _roles = [];
    IRepository _repository = repo;    ->  readonly IRepository _repository = repo;
    [JsonInclude] private int _n;      ->  [JsonInclude] private readonly int _n;

`dotnet format` cannot do this one: it ships no IDE0044 code fixer (verified at
both `--severity warn` and `--severity info` -- `--verify-no-changes` reports no
changes either way).

Skipped and reported rather than guessed at:
  * a declaration that already has `readonly` (so re-running is a no-op)
  * `const` and `volatile` fields -- neither can be combined with `readonly`
  * any line where the type token cannot be identified, e.g. a declaration split
    across lines with the modifiers above the identifier

IDE0044 only fires on fields never assigned outside their declaration or
constructor, so adding `readonly` should not break compilation. The script still
rebuilds afterwards and reports any errors, because "should not" is not "cannot".

Usage:
    uv run --no-project fix-ide0044.py --solution src/Foo.slnx [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): warning IDE0044",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)

# Leading whitespace, any same-line attribute groups, then the modifier run.
# `readonly` is deliberately absent: a declaration that already has it is skipped
# outright, so it must never be consumed here.
LEAD = re.compile(
    r"^(?P<head>\s*(?:\[[^\]]*\]\s*)*)"
    r"(?P<mods>(?:(?:public|private|protected|internal|static|new|unsafe|required|extern)\s+)*)"
)
BLOCKING = re.compile(r"\b(?:readonly|const|volatile)\b")


def run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return r.returncode, r.stdout + r.stderr
    except subprocess.CalledProcessError as e:
        return e.returncode, (e.stdout or "") + (e.stderr or "")


def build(solution):
    return run(["dotnet", "build", solution, "--no-restore", "--no-incremental",
                "-v", "q", "-nologo"])


def parse_diagnostics(output):
    """-> {resolved path: [(line, col), ...]} deduped, bottom-up."""
    sites = {}
    for m in DIAG.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")))
        )
    return {f: sorted(s, reverse=True) for f, s in sites.items()}


def insertion_column(line, ident_col):
    """Column at which to insert `readonly `, or (None, reason) if unsafe.

    `ident_col` is the 1-based column of the field identifier. Everything before
    it on the line is attributes, modifiers and the type.
    """
    prefix = line[: ident_col - 1]
    if BLOCKING.search(prefix):
        return None, "already readonly/const/volatile"
    m = LEAD.match(prefix)
    if not m:
        return None, "could not parse modifiers"
    at = m.end()
    # What remains between the modifiers and the identifier must be the type.
    # If it is empty, the declaration is split across lines and the identifier
    # sits alone -- inserting here would produce `readonly _field`.
    if not prefix[at:].strip():
        return None, "type not on the identifier's line"
    return at, None


def fix_file(text, entries, name, report):
    lines = text.split("\n")
    fixed_, notes = 0, []
    for line_no, col in entries:  # bottom-up, though line edits are independent
        raw = lines[line_no - 1]
        line = raw.rstrip("\r")
        carriage = raw[len(line):]
        at, reason = insertion_column(line, col)
        if at is None:
            notes.append(f"  SKIP {name}:{line_no} -- {reason}")
            continue
        lines[line_no - 1] = line[:at] + "readonly " + line[at:] + carriage
        report.append((name, line_no, line.strip(), lines[line_no - 1].strip()))
        fixed_ += 1
    return "\n".join(lines), fixed_, notes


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
    diagnostics = parse_diagnostics(build(str(solution))[1])
    if not diagnostics:
        print("No IDE0044 diagnostics.")
        return 0

    is_test = re.compile(r"Tests?\b")
    total = skipped = 0
    report = []

    for path, entries in sorted(diagnostics.items()):
        if args.skip_tests and is_test.search(str(path)):
            skipped += len(entries)
            continue

        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")  # preserve it; else every file's line 1 churns
        text = original = raw.decode("utf-8-sig")

        text, fixed_, notes = fix_file(text, entries, path.name, report)
        for n in notes:
            print(n)
        skipped += len(notes)
        total += fixed_

        if text != original and not args.dry_run:
            path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))

    for name, line_no, before, after in sorted(report):
        print(f"  {'WOULD FIX' if args.dry_run else 'FIXED'} {name}:{line_no}")
        print(f"      - {before}")
        print(f"      + {after}")

    verb = "Would make" if args.dry_run else "Made"
    print(f"\n{verb} {total} field(s) readonly   Skipped: {skipped}")
    if args.skip_tests:
        print("Test projects were excluded by --skip-tests.")
    if args.dry_run or not total:
        return 0

    print("\nRebuilding to check nothing broke ...")
    output = build(str(solution))[1]
    errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
    if errors:
        print(f"FAILED dotnet build ({len(errors)} error(s)) -- fix these, then re-run:")
        for loc, msg in errors[:40]:
            print(f"  {loc}: {msg}")
        if len(errors) > 40:
            print(f"  ... and {len(errors) - 40} more")
        return 1
    print("PASSED dotnet build -- no errors introduced.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
