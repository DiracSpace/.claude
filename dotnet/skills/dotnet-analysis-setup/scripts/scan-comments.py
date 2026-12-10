#!/usr/bin/env python3
"""Report the code comments in a .NET service, by category. Read-only.

No Roslyn rule flags a stale or redundant comment, so this scan is the warning. It
sorts every comment into one of four categories (see csharp_comments.py for the
rules behind each):

  dead-code     commented-out code whose newest line is older than --min-age-days
  redundant     the code already says it: labels, narrated steps, changelog notes,
                bare TODOs, signature-echo docs, restatements
  documents     carries a reason the code cannot: kept
  needs-review  the rules cannot settle it: a person or the model decides

It writes nothing. `dotnet-analysis-fix` clears `dead-code` and `redundant`.

Output:
    Scanned <files> files, <comments> comments
    COMMENTS <category> <count>                one line per category
    TOP <category> <file> <count>              the five files with most of each
    FINDING <category> <file>:<line> <reason> | <text>      with --details

Usage:
    uv run --no-project scan-comments.py --root backend/DiracSpace.Services.Forms
    uv run --no-project scan-comments.py --root backend/DiracSpace.Services.Forms --details --category needs-review
"""
import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from csharp_comments import (  # noqa: E402
    CATEGORIES, DEFAULT_MIN_AGE_DAYS, DOCUMENTS, classify_text, is_generated, iter_source_files,
)

TOP_FILES = 5


def label_for(path, root):
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--root", required=True, help="directory to scan for .cs files")
    ap.add_argument("--min-age-days", type=int, default=DEFAULT_MIN_AGE_DAYS,
                    help=f"commented-out code is dead past this age (default {DEFAULT_MIN_AGE_DAYS})")
    ap.add_argument("--details", action="store_true", help="list each finding, not just the counts")
    ap.add_argument("--category", action="append", choices=CATEGORIES, default=[],
                    help="with --details, list only this category (repeatable); default: all but documents")
    ap.add_argument("--no-git", action="store_true",
                    help="skip git history: commented-out code is never called dead")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"error: not a directory: {root}", file=sys.stderr)
        return 1

    counts = Counter()
    by_file = {category: Counter() for category in CATEGORIES}
    listed = []
    files = 0
    wanted = set(args.category) or set(CATEGORIES) - {DOCUMENTS}

    for path in iter_source_files(root):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        if is_generated(text):
            continue
        files += 1
        for finding in classify_text(text, path, args.min_age_days, ages={} if args.no_git else None):
            counts[finding.category] += 1
            label = label_for(path, root)
            by_file[finding.category][label] += 1
            if finding.category in wanted:
                preview = " ".join(finding.group.text.split())[:80]
                listed.append((finding.category, label, finding.group.start_line, finding.reason, preview))

    print(f"Scanned {files} files, {sum(counts.values())} comments")
    for category in CATEGORIES:
        print(f"COMMENTS {category} {counts[category]}")
    for category in CATEGORIES:
        if category == DOCUMENTS:
            continue
        for label, count in by_file[category].most_common(TOP_FILES):
            print(f"TOP {category} {label} {count}")
    if args.details:
        for category, label, line, reason, preview in sorted(listed):
            print(f"FINDING {category} {label}:{line} {reason} | {preview}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
