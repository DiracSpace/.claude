"""Mark members that do not touch instance data as static (CA1822).

Diagnostic-driven: CA1822 reports the file, line and column of the member NAME,
and the fix is one keyword inserted before the return type -- after the access
modifiers, and before `async`, since C# orders modifiers
`access static ... async`:

    private List<Foo> Select(...)         ->  private static List<Foo> Select(...)
    private async Task<T> ComputeAsync()  ->  private static async Task<T> ComputeAsync()

`dotnet format` cannot do this one in practice. The SDK ships
`CSharpMarkMembersAsStaticFixer`, but `dotnet format analyzers --diagnostics CA1822`
never surfaces the diagnostic, so it changes nothing and prints nothing (verified).

THIS IS THE MOST DANGEROUS OF THE FIX SCRIPTS, and the reason is not the
declaration but the CALL SITES. Adding `static` is source-breaking for any caller
that uses instance syntax: `this.Method()` and `other.Method()` both become
CS0176 ("member cannot be accessed with an instance reference"). Only implicit
`this` calls -- a bare `Method(...)` inside the same type -- keep compiling. And
on a public or protected member it is a binary-breaking change for anything
outside the assembly that this build will never see.

So the default is PRIVATE MEMBERS ONLY: those whose call sites all live in the
same file the script just rebuilt, where a break is caught immediately. Members
that are public, protected or internal are skipped and listed;
`--include-non-private` opts into them deliberately, and the caveat above is why
that flag is not the default.

Skipped and reported rather than guessed at: members already `static`, and
`abstract`/`virtual`/`override`/`extern` members, which cannot be static at all.

Usage:
    uv run --no-project fix-ca1822.py --solution src/Foo.slnx [--include-non-private]
                         [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CA1822: Member '(?P<member>[^']+)'",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)

# Leading whitespace, same-line attributes, then the ACCESS modifier run only.
# `static` belongs immediately after these and before `async`/`unsafe`/etc.
LEAD = re.compile(
    r"^(?P<head>\s*(?:\[[^\]]*\]\s*)*)"
    r"(?P<access>(?:(?:public|private|protected|internal)\s+)*)"
)
BLOCKING = re.compile(r"\b(?:static|abstract|virtual|override|extern)\b")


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
    """-> {resolved path: [(line, col, member), ...]} deduped, bottom-up."""
    sites = {}
    for m in DIAG.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")), m.group("member"))
        )
    return {f: sorted(s, reverse=True) for f, s in sites.items()}


def insertion_column(line, name_col, include_non_private):
    """Column at which to insert `static `, or (None, reason)."""
    prefix = line[: name_col - 1]
    if BLOCKING.search(prefix):
        return None, "already static, or abstract/virtual/override/extern"
    m = LEAD.match(prefix)
    if not m:
        return None, "could not parse modifiers"
    access = m.group("access").split()
    # No modifier on a class member means private. Anything explicitly wider has
    # call sites this build may not cover, so it needs the opt-in flag.
    if not include_non_private and access and "private" not in access:
        return None, f"{' '.join(access)} member -- needs --include-non-private"
    if not prefix[m.end():].strip():
        return None, "return type not on the member's line"
    return m.end(), None


def fix_file(text, entries, name, include_non_private, report):
    lines = text.split("\n")
    fixed_, notes = 0, []
    for line_no, col, member in entries:
        raw = lines[line_no - 1]
        line = raw.rstrip("\r")
        carriage = raw[len(line):]
        at, reason = insertion_column(line, col, include_non_private)
        if at is None:
            notes.append(f"  SKIP {name}:{line_no} {member} -- {reason}")
            continue
        lines[line_no - 1] = line[:at] + "static " + line[at:] + carriage
        report.append((name, line_no, line.strip(), lines[line_no - 1].strip()))
        fixed_ += 1
    return "\n".join(lines), fixed_, notes


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to build and scan")
    ap.add_argument("--include-non-private", action="store_true",
                    help="also convert public/protected/internal members (source- and "
                         "binary-breaking for callers outside this build)")
    ap.add_argument("--skip-tests", action="store_true", help="leave test projects untouched")
    ap.add_argument("--dry-run", action="store_true", help="report round 1 only, write nothing")
    ap.add_argument("--max-rounds", type=int, default=5, help="fixpoint iteration cap (default 5)")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1

    is_test = re.compile(r"Tests?\b")
    total = skipped = rounds = 0
    report = []

    # Marking one member static can leave its callers no longer touching instance
    # data, so the rule cascades. A single pass leaves warnings behind; iterate
    # until a build reports none.
    for rounds in range(1, args.max_rounds + 1):
        print(f"Building {solution.name} (round {rounds}) ...")
        diagnostics = parse_diagnostics(build(str(solution))[1])
        if not diagnostics:
            if rounds == 1:
                print("No CA1822 diagnostics.")
                return 0
            break

        round_fixed = 0
        for path, entries in sorted(diagnostics.items()):
            if args.skip_tests and is_test.search(str(path)):
                skipped += len(entries)
                continue

            raw = path.read_bytes()
            bom = raw.startswith(b"\xef\xbb\xbf")  # preserve it; else line 1 churns
            text = original = raw.decode("utf-8-sig")

            text, fixed_, notes = fix_file(text, entries, path.name,
                                           args.include_non_private, report)
            for n in notes:
                print(n)
            skipped += len(notes)
            total += fixed_
            round_fixed += fixed_

            if text != original and not args.dry_run:
                path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))

        if args.dry_run:
            print("\n(dry run: round 1 only -- a real run iterates, and this rule cascades)")
            break
        if not round_fixed:  # everything left was skipped; iterating will not help
            break

    for name, line_no, before, after in sorted(report):
        print(f"  {'WOULD FIX' if args.dry_run else 'FIXED'} {name}:{line_no}")
        print(f"      - {before}")
        print(f"      + {after}")

    verb = "Would mark" if args.dry_run else "Marked"
    plural = "" if rounds == 1 else "s"
    print(f"\n{verb} {total} member(s) static over {rounds} round{plural}   Skipped: {skipped}")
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
        if any("CS0176" in msg for _, msg in errors):
            print("\nCS0176 means a call site used instance syntax (`this.M()` or `obj.M()`).")
            print("Drop the receiver at those call sites, or revert that member.")
        return 1
    print("PASSED dotnet build -- no errors introduced.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
