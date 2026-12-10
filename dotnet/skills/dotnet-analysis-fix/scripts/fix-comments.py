#!/usr/bin/env python3
"""Remove dead and redundant code comments from a .NET solution.

No Roslyn rule flags them, so this script finds them itself, with the same
classifier `dotnet-analysis-setup`'s scan-comments.py reports from (see
csharp_comments.py for the rules). It removes only what the rules are sure of:

  dead-code   commented-out code whose newest line is older than --min-age-days in
              git history. Git is the archive; the comment is camouflage.
  redundant   a comment the code already says: a separator or section label, a
              `Step N` narration, a changelog or authorship note, a bare TODO, an
              empty comment, a signature-echo doc comment, or a line comment that
              restates the code beside it.

It never removes `documents` (a reason the code cannot give) or `needs-review`
(unsettled). A needs-review comment goes only by name: pass `--remove FILE:LINE`
(repeatable) once you have decided it, with FILE relative to the solution's
directory and LINE the comment's first line, as the dry run prints it.

Only comments change. Code on the same line stays, a comment with code after it on
its closing line is skipped, and a blank line left doubled or stranded by a removal
is tidied. Generated files are never touched. Test projects are included unless
--skip-tests is passed.

    uv run --no-project fix-comments.py --solution src/Foo.slnx --dry-run
    uv run --no-project fix-comments.py --solution src/Foo.slnx --category dead-code
    uv run --no-project fix-comments.py --solution src/Foo.slnx --remove Svc/Retry.cs:41

Usage:
    uv run --no-project fix-comments.py --solution src/Foo.slnx [--category dead-code|redundant ...]
        [--remove FILE:LINE ...] [--min-age-days N] [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from csharp_comments import (  # noqa: E402
    DEAD_CODE, DEFAULT_MIN_AGE_DAYS, REDUNDANT, classify_text, is_generated, iter_source_files,
)

ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)
REMOVABLE = (DEAD_CODE, REDUNDANT)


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


def label_for(path, root):
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def remove_groups(text, groups):
    """Return (new_text, removed, skipped) with `groups` removed from `text`.

    `skipped` holds (group, reason) pairs for comments left in place."""
    lines = text.split("\n")
    removed, skipped = [], []
    for group in sorted(groups, key=lambda g: g.start, reverse=True):
        first, last = group.start_line - 1, group.end_line - 1
        tail = lines[last][group.end - sum(len(x) + 1 for x in lines[:last]):]
        if tail.strip():
            skipped.append((group, "code follows the comment on its last line"))
            continue
        if group.trailing and first != last:
            skipped.append((group, "a block comment that trails code and spans lines"))
            continue
        if group.trailing:
            column = group.start - sum(len(x) + 1 for x in lines[:first])
            lines[first] = lines[first][:column].rstrip() + lines[first][len(lines[first]) - len(tail):]
            removed.append(group)
            continue
        del lines[first:last + 1]
        removed.append(group)
        before = lines[first - 1].strip() if first > 0 else None
        after = lines[first].strip() if first < len(lines) else None
        if after == "" and (before is None or before == "" or before.endswith("{")):
            del lines[first]
        elif after == "}" and before == "":
            del lines[first - 1]
    return "\n".join(lines), removed, skipped


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to scan and build")
    ap.add_argument("--category", action="append", choices=REMOVABLE, default=[],
                    help="category to remove (repeatable); default: dead-code and redundant")
    ap.add_argument("--remove", action="append", default=[], metavar="FILE:LINE",
                    help="also remove the comment starting at this line, whatever its category")
    ap.add_argument("--min-age-days", type=int, default=DEFAULT_MIN_AGE_DAYS,
                    help=f"commented-out code is dead past this age (default {DEFAULT_MIN_AGE_DAYS})")
    ap.add_argument("--skip-tests", action="store_true", help="leave test projects untouched")
    ap.add_argument("--dry-run", action="store_true", help="report planned changes, write nothing")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1
    root = solution.parent
    categories = set(args.category) or set(REMOVABLE)

    named = set()
    for entry in args.remove:
        name, _, line = entry.rpartition(":")
        if not name or not line.isdigit():
            print(f"error: --remove wants FILE:LINE, got {entry!r}", file=sys.stderr)
            return 1
        named.add((name.replace("\\", "/"), int(line)))

    is_test = re.compile(r"Tests?\b")
    report, skipped = [], []
    filtered = 0
    changes = {}

    for path in iter_source_files(root):
        label = label_for(path, root)
        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        text = raw.decode("utf-8-sig", errors="replace")
        if is_generated(text):
            continue

        picked = []
        for finding in classify_text(text, path, args.min_age_days):
            if finding.category in categories or (label, finding.group.start_line) in named:
                picked.append(finding)
        if not picked:
            continue
        if args.skip_tests and is_test.search(str(path)):
            filtered += len(picked)
            continue

        new_text, removed, left = remove_groups(text, [f.group for f in picked])
        by_group = {f.group: f for f in picked}
        for group in removed:
            report.append((label, group.start_line, by_group[group]))
        for group, reason in left:
            skipped.append((label, group.start_line, reason))
        if removed:
            changes[path] = (new_text, bom)

    verb = "WOULD REMOVE" if args.dry_run else "REMOVED"
    for label, line, finding in sorted(report, key=lambda r: (r[0], r[1])):
        preview = " ".join(finding.group.text.split())[:70]
        print(f"  {verb} {label}:{line} [{finding.category}] {finding.reason}")
        print(f"      {preview}")
    for label, line, reason in sorted(skipped):
        print(f"  SKIP {label}:{line} -- {reason}")

    verb = "Would remove" if args.dry_run else "Removed"
    print(f"\n{verb} {len(report)} comment(s) in {len(changes)} file(s)   Skipped: {len(skipped)}")
    if filtered:
        print(f"Test projects were excluded by --skip-tests ({filtered} comment(s)).")
    if args.dry_run or not changes:
        return 0

    for path, (new_text, bom) in changes.items():
        path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + new_text.encode("utf-8"))

    print("\nRebuilding to check nothing broke ...")
    output = build(str(solution))[1]
    errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
    if errors:
        print(f"FAILED dotnet build ({len(errors)} error(s)) -- fix these, then re-run:")
        for loc, msg in errors[:40]:
            print(f"  {loc}: {msg}")
        print("\nA comment inside an `#if` block, or one a source generator reads, can matter to the build.")
        return 1
    print("PASSED dotnet build -- no errors introduced.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
