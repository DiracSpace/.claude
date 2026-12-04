#!/usr/bin/env python3
"""Make string comparisons explicitly ordinal (CA1310, CA1309, CA1307).

Three rules, one concern. CA1310 and CA1307 report a call that HAS a
`StringComparison` overload and isn't using it; CA1309 reports one that is using
it, but with an invariant-culture member where an ordinal one is wanted. So this
script has two passes -- insert an argument, or swap a member -- both driven off
the reported position:

    uri.EndsWith("/ed-fi/")                     ->  uri.EndsWith("/ed-fi/", StringComparison.Ordinal)
    template.Replace(a, b)                      ->  template.Replace(a, b, StringComparison.Ordinal)
    r.Equals(x, InvariantCultureIgnoreCase)     ->  r.Equals(x, StringComparison.OrdinalIgnoreCase)

THE RULES CARRY DIFFERENT RISK, and it is worth relaying which is which:

  CA1309 ("use ordinal string comparison") swaps InvariantCulture for Ordinal
  (and InvariantCultureIgnoreCase for OrdinalIgnoreCase). Like CA1310 this is a
  behavioural change -- invariant-culture comparison applies linguistic rules
  that ordinal does not -- but the rule only fires where the analyzer judges the
  comparison non-linguistic, which is the same judgement CA1310 makes.


  CA1307 ("for clarity of intent") fires on calls that are ALREADY ordinal --
  `string.Replace(string, string)` does an ordinal replace today. Adding
  `StringComparison.Ordinal` changes nothing at runtime; it only makes the
  existing behaviour explicit. Safe to apply unreviewed.

  CA1310 ("for correctness") fires on `StartsWith`/`EndsWith`/`IndexOf`/`Compare`
  overloads that use CurrentCulture today. Switching them to Ordinal IS a
  behavioural change: culture-sensitive comparison can treat some sequences as
  equal that ordinal does not, and can ignore zero-width characters. For the
  usual subjects -- URIs, file paths, identifiers, protocol tokens -- Ordinal is
  what was meant and is faster, but the sites deserve a look. `--dry-run` prints
  the source line at each one so they can be eyeballed before anything is written.

`--comparison` chooses the value (default `Ordinal`). It applies to every site in
the run, so if a service mixes genuinely culture-sensitive comparisons with
ordinal ones, fix the ordinal majority with this script and handle the rest by
hand rather than picking a comparison that is wrong for half of them.

No `using` is added: `StringComparison` lives in `System`, which is covered by
`ImplicitUsings` (enabled by default on modern SDK projects). If a project has
neither, the post-apply build reports CS0103 and a `using System;` is needed
there.

Not CA1311: its fix is a method rename (`ToUpper(...)` -> `ToUpperInvariant()`),
a different shape. In practice `fix-ca1305.py` already clears it, because adding
`CultureInfo.InvariantCulture` for CA1304 satisfies CA1311 on the same call.

Usage:
    uv run --no-project fix-ca1310.py --solution src/Foo.slnx [--comparison Ordinal]
                         [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CA13(?:07|10):.*?with a call to '(?P<overload>[^']+)'",
    re.MULTILINE,
)
# CA1309 is the mirror image: the comparison is already explicit, but uses an
# invariant-culture member where an ordinal one is wanted. No overload to read --
# just a token swap at the reported position.
DIAG_ORDINAL = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): warning CA1309",
    re.MULTILINE,
)
# Longest first: IgnoreCase must match before the bare form.
ORDINAL_MAP = [
    ("StringComparison.InvariantCultureIgnoreCase", "StringComparison.OrdinalIgnoreCase"),
    ("StringComparison.InvariantCulture", "StringComparison.Ordinal"),
]
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)

COMPARISONS = [
    "Ordinal", "OrdinalIgnoreCase",
    "InvariantCulture", "InvariantCultureIgnoreCase",
    "CurrentCulture", "CurrentCultureIgnoreCase",
]


def run(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return r.returncode, r.stdout + r.stderr
    except subprocess.CalledProcessError as e:
        return e.returncode, (e.stdout or "") + (e.stderr or "")


def build(solution):
    return run(["dotnet", "build", solution, "--no-restore", "--no-incremental",
                "-v", "q", "-nologo"])


def match_paren(text, open_i):
    """Index of the ')' closing the '(' at `open_i`, skipping string literals."""
    i, depth = open_i + 1, 1
    while i < len(text):
        c = text[i]
        if c in "\"'":
            quote, verbatim = c, c == '"' and text[i - 1 : i] == "@"
            i += 1
            while i < len(text):
                if verbatim and text[i : i + 2] == '""' or not verbatim and text[i] == "\\":
                    i += 2
                elif text[i] == quote:
                    i += 1
                    break
                else:
                    i += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    return None


def offset(text, line, col):
    """Walk real newlines: splitlines()+1 under-counts by one char per CRLF line."""
    i = 0
    for _ in range(line - 1):
        i = text.index("\n", i) + 1
    return i + col - 1


def parse_diagnostics(output):
    """-> {resolved path: [(line, col, rule, method), ...]} deduped, bottom-up.

    Both rule families land in one list so a file carrying a mix is edited
    strictly bottom-up; otherwise an edit on an earlier line would shift the
    offsets of a later one.
    """
    sites = {}
    for m in DIAG.finditer(output):
        rule = "CA1307" if "CA1307" in m.group(0) else "CA1310"
        method = m.group("overload").partition("(")[0].rsplit(".", 1)[-1]
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")), rule, method)
        )
    for m in DIAG_ORDINAL.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")), "CA1309", "")
        )
    return {f: sorted(s, reverse=True) for f, s in sites.items()}


def fix_file(text, entries, name, value, report):
    fixed_, notes = 0, []
    for line, col, rule, method in entries:  # bottom-up: offsets stay valid
        start = offset(text, line, col)
        source = text[text.rfind("\n", 0, start) + 1 : text.find("\n", start)].strip()

        if rule == "CA1309":  # swap the invariant member for its ordinal twin
            window = text[start : start + 400]
            for old, new in ORDINAL_MAP:
                found = window.find(old)
                if found != -1:
                    at = start + found
                    text = text[:at] + new + text[at + len(old) :]
                    report.append((rule, name, line, source))
                    fixed_ += 1
                    break
            else:
                notes.append(f"  SKIP {name}:{line} -- no invariant-culture member at column")
            continue

        m = re.compile(re.escape(method) + r"\s*\(").search(text, start, start + 400)
        if not m:
            notes.append(f"  SKIP {name}:{line} {method} -- call not found at reported column")
            continue
        close_i = match_paren(text, m.end() - 1)
        if close_i is None:
            notes.append(f"  SKIP {name}:{line} {method} -- unbalanced parens")
            continue
        report.append((rule, name, line, source))
        text = text[:close_i] + f", StringComparison.{value}" + text[close_i:]
        fixed_ += 1
    return text, fixed_, notes


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to build and scan")
    ap.add_argument("--comparison", default="Ordinal", choices=COMPARISONS,
                    help="StringComparison member to insert (default: Ordinal)")
    ap.add_argument("--skip-tests", action="store_true", help="leave test projects untouched")
    ap.add_argument("--dry-run", action="store_true", help="report planned changes, write nothing")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1

    if args.comparison.startswith("InvariantCulture"):
        print(f"WARNING: --comparison {args.comparison} is exactly what CA1309 exists to flag.",
              file=sys.stderr)
        print("         Inserted sites will be reported by CA1309 on the next build.",
              file=sys.stderr)

    print(f"Building {solution.name} ...")
    diagnostics = parse_diagnostics(build(str(solution))[1])
    if not diagnostics:
        print("No CA1310/CA1309/CA1307 diagnostics.")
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

        text, fixed_, notes = fix_file(text, entries, path.name, args.comparison, report)
        for n in notes:
            print(n)
        skipped += len(notes)
        total += fixed_

        if text != original and not args.dry_run:
            path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))

    # Show the source line at each site: CA1310 changes comparison semantics, so
    # these want eyeballing in a way an argument-insertion count does not convey.
    for rule in ("CA1310", "CA1309", "CA1307"):
        rows = [r for r in report if r[0] == rule]
        if not rows:
            continue
        risk = {
            "CA1310": "behavioural change",
            "CA1309": "behavioural change: invariant -> ordinal",
            "CA1307": "no runtime change",
        }[rule]
        print(f"\n{rule} ({len(rows)} site(s), {risk}):")
        for _, name, line, source in sorted(rows, key=lambda r: (r[1], r[2])):
            print(f"  {name}:{line}")
            print(f"      {source}")

    verb = "Would fix" if args.dry_run else "Fixed"
    print(f"\n{verb}: {total} site(s) "
          f"(inserting StringComparison.{args.comparison}; CA1309 swaps to the ordinal twin)"
          f"   Skipped: {skipped}")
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
