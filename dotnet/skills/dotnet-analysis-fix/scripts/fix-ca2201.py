#!/usr/bin/env python3
"""Retype throws of reserved exception types (CA2201) -- policy supplied by you.

CA2201 fires on `throw new Exception(...)`, `throw new NullReferenceException(...)`
and the rest of the reserved set: types the runtime raises itself, or that are too
vague to tell a caller anything.

    StringExtensions.cs(85,19): warning CA2201: Exception type
    System.NullReferenceException is reserved by the runtime

WHICH TYPE TO THROW INSTEAD IS NOT MECHANICAL, so this script will not choose. The
same `throw new Exception("...")` is an `InvalidOperationException` in one method
and an `ArgumentException` in the next, and the choice changes which `catch` blocks
match -- behaviour, not formatting. There is no code fixer either (`dotnet format
analyzers --diagnostics CA2201` prints "Unable to fix CA2201. No associated code
fix found.", verified on SDK 10.0.400), and no IDE quick-fix, for the same reason.

So: run it with no `--map` and it is a report -- every site, with the type thrown
and the source line, which is what you need to decide. Run it with `--map
Old=New` (repeatable) and it applies exactly the policy you stated, including the
`<exception cref="Old">` in the doc comment above, which is the part that gets
forgotten by hand.

    uv run --no-project fix-ca2201.py --solution src/Foo.slnx                                  # report
    uv run --no-project fix-ca2201.py --solution src/Foo.slnx --map Exception=InvalidOperationException

ARGUMENT EXCEPTIONS ARE REFUSED, deliberately. `ArgumentNullException`,
`ArgumentException` and `ArgumentOutOfRangeException` take the PARAMETER NAME
first, not a message, so swapping the type name alone turns

    throw new NullReferenceException("The object reference was null")
    throw new ArgumentNullException("The object reference was null")

into an exception whose message reads "Value cannot be null. (Parameter 'The
object reference was null')". The type is right and the output is nonsense. Those
sites are listed and left alone: they need the argument list rewritten too, which
is a person's edit. `ArgumentNullException.ThrowIfNull(x)` is usually what the
guard clause wanted anyway.

Usage:
    uv run --no-project fix-ca2201.py --solution src/Foo.slnx [--map Old=New ...] [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CA2201: Exception type (?P<type>[\w.]+) (?P<why>is reserved by the runtime|"
    r"is not sufficiently specific)",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)

DOC_LINE = re.compile(r"^\s*///")

# These take a parameter name as their first argument, so a bare type swap
# silently repurposes the message. See the module docstring.
PARAM_FIRST = {"ArgumentNullException", "ArgumentException", "ArgumentOutOfRangeException"}


def run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return r.returncode, r.stdout + r.stderr
    except subprocess.CalledProcessError as e:
        return e.returncode, (e.stdout or "") + (e.stderr or "")
    except FileNotFoundError:
        return 127, f"command not found: {cmd[0]}"


def build(solution):
    return run(["dotnet", "build", solution, "--no-restore", "--no-incremental",
                "-v", "q", "-nologo"])


def label_for(path, solution):
    try:
        return path.relative_to(solution.parent).as_posix()
    except ValueError:
        return str(path)


def parse_diagnostics(output):
    """-> {path: [(line, col, short type name, why), ...]} bottom-up."""
    sites = {}
    for m in DIAG.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")),
             m.group("type").rsplit(".", 1)[-1], m.group("why"))
        )
    return {f: sorted(s, reverse=True) for f, s in sites.items()}


def doc_block(lines, throw_index):
    """The `///` block above the member containing this throw, as (first, last).

    Walks up to the nearest declaration-ish line, then takes the doc comment
    sitting on top of it. Returns (None, None) when there is none."""
    i = throw_index
    while i > 0 and not DOC_LINE.match(lines[i - 1]):
        if i < throw_index - 60:
            return None, None
        i -= 1
    if i == 0 or not DOC_LINE.match(lines[i - 1]):
        return None, None
    last = i - 1
    first = last
    while first > 0 and DOC_LINE.match(lines[first - 1]):
        first -= 1
    return first, last


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to build and scan")
    ap.add_argument("--map", action="append", default=[], metavar="Old=New",
                    help="replacement policy, e.g. --map Exception=InvalidOperationException")
    ap.add_argument("--skip-tests", action="store_true", help="leave test projects untouched")
    ap.add_argument("--dry-run", action="store_true", help="report planned changes, write nothing")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1

    policy = {}
    for entry in args.map:
        if "=" not in entry:
            print(f"error: --map wants Old=New, got {entry!r}", file=sys.stderr)
            return 1
        old, new = (x.strip() for x in entry.split("=", 1))
        if not old or not new:
            print(f"error: --map wants Old=New, got {entry!r}", file=sys.stderr)
            return 1
        policy[old.rsplit(".", 1)[-1]] = new

    print(f"Building {solution.name} ...")
    code, output = build(str(solution))
    if code != 0:
        errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
        print(f"FAILED dotnet build (exit {code}) -- nothing scanned. Run `dotnet restore` "
              "first, or fix these:", file=sys.stderr)
        for loc, msg in errors[:20] or [("", output.strip()[-1500:])]:
            print(f"  {loc}: {msg}", file=sys.stderr)
        return 1

    diagnostics = parse_diagnostics(output)
    if not diagnostics:
        print("No CA2201 diagnostics.")
        return 0

    is_test = re.compile(r"Tests?\b")
    report, skipped, unmapped = [], [], []
    total = filtered = 0

    for path, entries in sorted(diagnostics.items()):
        if args.skip_tests and is_test.search(str(path)):
            filtered += len(entries)
            continue

        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        lines = raw.decode("utf-8-sig").split("\n")
        label = label_for(path, solution)
        changed = False

        for line_no, col, thrown, why in entries:  # bottom-up
            raw_line = lines[line_no - 1]
            line = raw_line.rstrip("\r")
            carriage = raw_line[len(line):]
            source = line.strip()

            target = policy.get(thrown)
            if target is None:
                unmapped.append((label, line_no, thrown, why, source))
                continue
            if target.rsplit(".", 1)[-1] in PARAM_FIRST:
                skipped.append((label, line_no, (
                    f"{thrown} -> {target}: that type takes a parameter NAME first, so a type "
                    "swap alone would turn the message into a parameter name; rewrite by hand")))
                continue

            pattern = re.compile(r"(?<!\w)new\s+(?:[\w.]+\.)?" + re.escape(thrown) + r"(?!\w)")
            m = pattern.search(line, max(0, col - 1 - len("throw ")))
            if not m:
                skipped.append((label, line_no,
                                f"no `new {thrown}` on the reported line: {source[:60]}"))
                continue

            lines[line_no - 1] = (line[:m.start()] + f"new {target}" + line[m.end():] + carriage)
            doc_first, doc_last = doc_block(lines, line_no - 1)
            doc_hits = 0
            if doc_first is not None:
                cref = re.compile(r'(cref\s*=\s*")(?:[\w.]+\.)?' + re.escape(thrown) + r'(")')
                for i in range(doc_first, doc_last + 1):
                    new_doc, n = cref.subn(rf"\1{target}\2", lines[i])
                    lines[i], doc_hits = new_doc, doc_hits + n
            report.append((label, line_no, thrown, target, doc_hits, source))
            total += 1
            changed = True

        if changed and not args.dry_run:
            path.write_bytes(
                (b"\xef\xbb\xbf" if bom else b"") + "\n".join(lines).encode("utf-8")
            )

    verb = "WOULD RETYPE" if args.dry_run else "RETYPED"
    for label, line_no, thrown, target, doc_hits, source in sorted(report):
        print(f"  {verb} {label}:{line_no}  {thrown} -> {target}"
              f"{f'  (+{doc_hits} doc cref)' if doc_hits else ''}")
        print(f"      {source[:100]}")
    for label, line_no, reason in sorted(skipped):
        print(f"  SKIP {label}:{line_no} -- {reason}")

    if unmapped:
        print(f"\n{len(unmapped)} site(s) with no --map entry -- decide the replacement per site:")
        for label, line_no, thrown, why, source in sorted(unmapped):
            print(f"  {label}:{line_no}  throws {thrown} ({why})")
            print(f"      {source[:100]}")
        print("\nThen re-run with e.g. --map Exception=InvalidOperationException")

    verb = "Would retype" if args.dry_run else "Retyped"
    print(f"\n{verb} {total} throw(s)   Skipped: {len(skipped)}   Unmapped: {len(unmapped)}")
    if filtered:
        print(f"Test projects were excluded by --skip-tests ({filtered} site(s)).")
    if args.dry_run or not total:
        return 0

    print("\nRebuilding to check nothing broke ...")
    output = build(str(solution))[1]
    errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
    if errors:
        print(f"FAILED dotnet build ({len(errors)} error(s)) -- fix these, then re-run:")
        for loc, msg in errors[:40]:
            print(f"  {loc}: {msg}")
        print("\nCS0246 means the replacement type needs a `using`; CS1503 means its constructor")
        print("does not take those arguments.")
        return 1
    print("PASSED dotnet build -- no errors introduced.")
    print("NOTE: a caller catching the old type no longer catches this throw. Check for")
    print("      `catch (" + ", ".join(sorted({r[2] for r in report})) + ")` around these calls.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
