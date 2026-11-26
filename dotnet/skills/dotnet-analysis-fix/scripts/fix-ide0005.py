#!/usr/bin/env python3
"""Remove unnecessary using directives (IDE0005).

IDE0005 reports the file and line of each redundant `using`, so the remediation
is a line deletion -- no analysis, no parsing beyond a sanity check that the
reported line really is a using *directive* and not a `using var`/`using (...)`
statement. Lines are deleted bottom-up so earlier line numbers stay valid.

Unlike the other fix-* scripts this one can break the build: the compiler and the
IDE analyzer occasionally disagree, most often around `#if` conditional
compilation, multi-targeting, or a using needed only by a source generator. That
is expected and recoverable -- after applying, the script rebuilds and prints any
errors with their file and line so they can be fixed in-session or by hand. Run
`--dry-run` first; it prints every directive it would remove.

Requires `<GenerateDocumentationFile>true</GenerateDocumentationFile>`, which the
`recommended` and `strict` levels of dotnet-analysis-setup already set. Without it the
compiler does not emit IDE0005 at build time and this script will correctly find
nothing -- if a service obviously has unused usings and this reports zero, check
that property first.

Usage:
    uv run --no-project fix-ide0005.py --solution src/Foo.slnx [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),\d+\): warning IDE0005",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)


def is_using_directive(line):
    """True for `using X;` / `global using X;` / `using A = B;` / `using static X;`.

    False for the `using var x = ...;` and `using (...)` statement forms, which
    share the keyword but must never be deleted.
    """
    s = line.strip()
    if not s.endswith(";"):
        return False
    for prefix in ("global using ", "using "):
        if s.startswith(prefix):
            body = s[len(prefix):].lstrip()
            return not body.startswith(("var ", "("))
    return False


def line_span(text, line):
    """(start, end) offsets of `line`, including its newline. CRLF-safe."""
    start = 0
    for _ in range(line - 1):
        start = text.index("\n", start) + 1
    end = text.find("\n", start)
    return (start, len(text)) if end == -1 else (start, end + 1)


def run_build(solution):
    cmd = ["dotnet", "build", solution, "--no-restore", "--no-incremental", "-v", "q", "-nologo"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return r.returncode, r.stdout + r.stderr
    except subprocess.CalledProcessError as e:
        # A failing build is a reportable outcome here, not a crash: this script
        # exists to surface the errors its own removals caused.
        return e.returncode, (e.stdout or "") + (e.stderr or "")


def parse_diagnostics(output):
    """-> {resolved path: [line, ...]} deduped, descending."""
    sites = {}
    for m in DIAG.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(int(m.group("line")))
    return {f: sorted(s, reverse=True) for f, s in sites.items()}


def remove_round(diagnostics, args, is_test):
    """Delete the reported directives. -> (removed, skipped, [(file, [directives])])"""
    removed = skipped = 0
    changed = []
    for path, lines in sorted(diagnostics.items()):
        if args.skip_tests and is_test.search(str(path)):
            skipped += len(lines)
            continue

        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")  # preserve it; else every file's line 1 churns
        text = original = raw.decode("utf-8-sig")
        taken = []

        for line in lines:  # descending: earlier line numbers stay valid
            start, end = line_span(text, line)
            directive = text[start:end].rstrip("\r\n")
            if not is_using_directive(directive):
                print(f"  SKIP {path.name}:{line} -- not a using directive: {directive.strip()!r}")
                skipped += 1
                continue
            text = text[:start] + text[end:]
            taken.append(directive.strip())
            removed += 1

        if text != original:
            changed.append((path.name, sorted(taken)))
            if not args.dry_run:
                path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
    return removed, skipped, changed


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to build and scan")
    ap.add_argument("--skip-tests", action="store_true", help="leave test projects untouched")
    ap.add_argument("--dry-run", action="store_true", help="report round 1 only, write nothing")
    ap.add_argument("--max-rounds", type=int, default=5, help="fixpoint iteration cap (default 5)")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1

    is_test = re.compile(r"Tests?\b")
    total_removed = total_skipped = rounds = 0

    # Removals cascade: clearing one batch lets the analyzer see usings it could
    # not previously prove unnecessary, so a single pass leaves warnings behind.
    # Iterate until a build reports none.
    for rounds in range(1, args.max_rounds + 1):
        print(f"Building {solution.name} (round {rounds}) ...")
        diagnostics = parse_diagnostics(run_build(str(solution))[1])
        if not diagnostics:
            if rounds == 1:
                print("No IDE0005 diagnostics.")
                print("(If unexpected, check <GenerateDocumentationFile>true</GenerateDocumentationFile>.)")
                return 0
            break

        removed, skipped, changed = remove_round(diagnostics, args, is_test)
        total_removed += removed
        total_skipped += skipped
        for name, taken in changed:
            print(f"  {'WOULD REMOVE' if args.dry_run else 'REMOVED'} {name}")
            for d in taken:
                print(f"      {d}")

        if args.dry_run:
            print("\n(dry run: showing round 1 only -- a real run iterates, and removals cascade)")
            break
        if not removed:  # everything left was skipped; iterating will not help
            break

    verb = "Would remove" if args.dry_run else "Removed"
    plural = "" if rounds == 1 else "s"
    print(f"\n{verb}: {total_removed} using directive(s) over {rounds} round{plural}"
          f"   Skipped: {total_skipped}")
    if args.skip_tests:
        print("Test projects were excluded by --skip-tests.")
    if args.dry_run or not total_removed:
        return 0

    # Removing a using can break compilation where the analyzer and the compiler
    # disagree. Surface any breakage with locations rather than leaving it to be
    # discovered later.
    print("\nRebuilding to check nothing broke ...")
    _code, output = run_build(str(solution))
    errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
    if not errors:
        print("PASSED dotnet build -- no errors introduced.")
        return 0
    print(f"FAILED dotnet build ({len(errors)} error(s)) -- fix these, then re-run:")
    for loc, msg in errors[:40]:
        print(f"  {loc}: {msg}")
    if len(errors) > 40:
        print(f"  ... and {len(errors) - 40} more")
    return 1


if __name__ == "__main__":
    sys.exit(main())
