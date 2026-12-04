#!/usr/bin/env python3
"""Convert eligible classes to primary constructors (IDE0290).

Unlike the other fix-* scripts this one writes no code of its own -- the Roslyn
code fixer already ships a correct transformation, so this wraps
`dotnet format style --diagnostics IDE0290` and adds the things the bare CLI does
not give you: a site count, a dry run that lists them, test-project exclusion, and
a post-apply build so breakage is reported rather than discovered later.

NO .editorconfig PREREQUISITE. `csharp_style_prefer_primary_constructors` already
defaults to true and IDE0290's default severity is suggestion, so
`--severity info` picks the rule up as-is. Nothing needs to be added to the
managed region and no level gating is required: because the rule stays at
suggestion, it is never emitted as a build warning and so can never become an
error, not even at `strict` where warnings are errors.

THIS IS A REFACTOR, NOT AN ARGUMENT INSERTION. It rewrites class declarations,
deletes constructors and private readonly fields, and renames every reference
from `_foo` to `foo`. The blast radius is far larger than the other scripts --
210 classes on the first service this ran against. Review the diff, and run the
test suite, not just the build.

Usage:
    uv run --no-project fix-ide0290.py --solution src/Foo.slnx [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

SITE = re.compile(r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),\d+\): info IDE0290", re.MULTILINE)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)


def run(cmd):
    """Run a command, returning (exit code, combined output). Never raises."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return r.returncode, r.stdout + r.stderr
    except subprocess.CalledProcessError as e:
        # Non-zero is meaningful here: --verify-no-changes uses it to signal
        # "changes needed", and a failed build is what this script must report.
        return e.returncode, (e.stdout or "") + (e.stderr or "")


def test_project_dirs(root):
    """Directories of test projects, for `dotnet format --exclude`."""
    is_test = re.compile(r"Tests?\b")
    return sorted(
        {p.parent for p in root.rglob("*.csproj") if is_test.search(p.stem)}
    )


def format_cmd(solution, exclude, verify):
    cmd = [
        "dotnet", "format", "style", str(solution),
        "--diagnostics", "IDE0290",
        "--severity", "info",
        "--no-restore",
    ]
    if verify:
        cmd.append("--verify-no-changes")
    if exclude:
        cmd.append("--exclude")
        cmd.extend(str(d) for d in exclude)
    return cmd


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to format")
    ap.add_argument("--skip-tests", action="store_true", help="leave test projects untouched")
    ap.add_argument("--dry-run", action="store_true", help="list the sites, write nothing")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1

    exclude = test_project_dirs(solution.parent) if args.skip_tests else []
    if exclude:
        print(f"Excluding {len(exclude)} test project(s).")

    print(f"Scanning {solution.name} for IDE0290 ...")
    _, output = run(format_cmd(solution, exclude, verify=True))
    sites = sorted({(m.group("file"), int(m.group("line"))) for m in SITE.finditer(output)})
    if not sites:
        print("No IDE0290 sites.")
        return 0

    by_file = {}
    for f, line in sites:
        by_file.setdefault(Path(f).name, []).append(line)
    for name in sorted(by_file):
        print(f"  {name}: {len(by_file[name])} class(es)")
    print(f"\n{'Would convert' if args.dry_run else 'Converting'}: "
          f"{len(sites)} class(es) in {len(by_file)} file(s)")

    if args.dry_run:
        return 0

    code, output = run(format_cmd(solution, exclude, verify=False))
    if code != 0:
        print(f"\nFAILED dotnet format (exit {code}):", file=sys.stderr)
        print(output[-4000:], file=sys.stderr)
        return 1

    # A refactor this broad can compile-break where the fixer and the compiler
    # disagree; surface it here rather than leaving it to be found later.
    print("\nRebuilding to check nothing broke ...")
    code, output = run(
        ["dotnet", "build", str(solution), "--no-restore", "--no-incremental", "-v", "q", "-nologo"]
    )
    errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
    if errors:
        print(f"FAILED dotnet build ({len(errors)} error(s)) -- fix these, then re-run:")
        for loc, msg in errors[:40]:
            print(f"  {loc}: {msg}")
        if len(errors) > 40:
            print(f"  ... and {len(errors) - 40} more")
        return 1

    print("PASSED dotnet build -- no errors introduced.")
    print("NOTE: this rewrote class declarations, fields and references. Review the")
    print("      diff and run the test suite -- a passing build is not enough here.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
