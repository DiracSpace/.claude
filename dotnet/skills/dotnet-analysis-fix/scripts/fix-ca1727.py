#!/usr/bin/env python3
"""PascalCase the named placeholders in logging message templates (CA1727).

`logger.LogInformation("[{serviceName}] token for {userId}", ...)`
                    -> `logger.LogInformation("[{ServiceName}] token for {UserId}", ...)`

Diagnostic-driven, like fix-ca1305.py: CA1727 reports the line and column of the
message-template literal itself, so this script never has to guess which string
is a template. It reads the literal at the reported position and uppercases the
first letter of each named placeholder inside it. Nothing outside the braces is
touched, and the argument list is untouched -- placeholder names are matched to
arguments positionally, so renaming them cannot change which value is logged.

Placeholder handling:
  {userId}          -> {UserId}
  {@user} {$user}   -> {@User} {$User}     Serilog destructure/stringify operators kept
  {userId:000}      -> {UserId:000}        format and alignment suffixes kept
  {0}                                      positional, left alone
  {{literal}}                              escaped braces, left alone

Handles regular, verbatim (@"") and raw (\"\"\") literals. Interpolated strings are
skipped and reported: their braces hold C# expressions, and recasing one would
change an identifier rather than a placeholder name.

CAUTION worth relaying to the user before applying: a placeholder name IS the
structured-log property name emitted to the sink (App Insights, Seq, Elastic).
Renaming `{serviceName}` to `{ServiceName}` renames that field, so saved queries,
dashboards and alerts keyed on the old name need updating. The rewrite is
mechanical; the operational consequence is not.

Usage:
    uv run --no-project fix-ca1727.py --solution src/Foo.slnx [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): warning CA1727",
    re.MULTILINE,
)

# {optional @ or $ operator}{name}{optional :format or ,alignment}
# The lookbehind leaves `{{escaped}}` braces alone.
PLACEHOLDER = re.compile(r"(?<!\{)\{([@$]?)([A-Za-z_][A-Za-z0-9_]*)([,:][^{}]*)?\}")


def pascalize(template):
    """Uppercase the first letter of every named placeholder in `template`."""
    def repl(m):
        operator, name, suffix = m.group(1), m.group(2), m.group(3) or ""
        return "{" + operator + name[:1].upper() + name[1:] + suffix + "}"
    return PLACEHOLDER.sub(repl, template)


def literal_span(text, i):
    """(start, end) of the *contents* of the string literal beginning at `i`."""
    if text[i] == "@" and text[i + 1 : i + 2] == '"':  # verbatim: "" escapes a quote
        j = i + 2
        while j < len(text):
            if text[j] == '"':
                if text[j + 1 : j + 2] == '"':
                    j += 2
                    continue
                return i + 2, j
            j += 1
        return None
    if text[i] != '"':
        return None
    if text[i : i + 3] == '"""':  # raw string literal
        close = text.find('"""', i + 3)
        return (i + 3, close) if close != -1 else None
    j = i + 1  # regular literal
    while j < len(text):
        if text[j] == "\\":
            j += 2
            continue
        if text[j] == '"':
            return i + 1, j
        j += 1
    return None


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
    """-> {resolved path: [(line, col), ...]} deduped, bottom-up."""
    sites = {}
    for m in DIAG.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")))
        )
    return {f: sorted(s, reverse=True) for f, s in sites.items()}


def fix_file(text, entries, name):
    templates, renamed, notes = 0, 0, []
    for line, col in entries:  # bottom-up: earlier offsets stay valid
        start = offset(text, line, col)
        if "$" in text[max(0, start - 2) : start]:
            notes.append(f"  SKIP {name}:{line} -- interpolated string, not a template")
            continue
        span = literal_span(text, start)
        if span is None:
            notes.append(f"  SKIP {name}:{line} -- no string literal at reported column")
            continue
        s, e = span
        original = text[s:e]
        rewritten = pascalize(original)
        if rewritten == original:
            continue
        renamed += sum(
            1 for a, b in zip(PLACEHOLDER.findall(original), PLACEHOLDER.findall(rewritten))
            if a != b
        )
        text = text[:s] + rewritten + text[e:]
        templates += 1
    return text, templates, renamed, notes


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
        print("No CA1727 diagnostics.")
        return 0

    is_test = re.compile(r"Tests?\b")
    total_templates = total_renamed = skipped = 0
    changed = []

    for path, entries in sorted(diagnostics.items()):
        if args.skip_tests and is_test.search(str(path)):
            skipped += len(entries)
            continue

        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")  # preserve it; else every file's line 1 churns
        text = original = raw.decode("utf-8-sig")

        text, templates, renamed, notes = fix_file(text, entries, path.name)
        for n in notes:
            print(n)
        skipped += len(notes)
        total_templates += templates
        total_renamed += renamed

        if text != original:
            changed.append(f"{path.name}  ({templates} template(s), {renamed} placeholder(s))")
            if not args.dry_run:
                path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))

    for c in changed:
        print(f"  {'WOULD FIX' if args.dry_run else 'FIXED'} {c}")
    verb = "Would rename" if args.dry_run else "Renamed"
    print(f"\n{verb}: {total_renamed} placeholder(s) in {total_templates} template(s)   Skipped: {skipped}")
    if total_renamed:
        print("NOTE: placeholder names are structured-log property names -- queries and")
        print("      dashboards keyed on the old casing need updating.")
    if args.skip_tests:
        print("Test projects were excluded by --skip-tests.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
