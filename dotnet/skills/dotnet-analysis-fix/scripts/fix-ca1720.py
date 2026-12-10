#!/usr/bin/env python3
"""Rename parameters whose name contains a type name (CA1720) -- policy supplied by you.

CA1720 fires on an identifier that spells out its data type, such as `intValue`,
`stringName` or `guid`:

    Foo.cs(12,34): warning CA1720: Identifier 'intValue' contains type name

WHAT TO CALL IT INSTEAD IS NOT MECHANICAL, so this script will not choose. Dropping
the type word turns `intValue` into `value`, `stringName` into `name`, and `guid`
into nothing; the right name is whatever the value MEANS (`retryCount`,
`displayName`, `userId`), and that is a person's call. There is no code fixer
either, so the IDE offers no quick-fix.

So: run it with no `--map` and it is a report -- every flagged identifier with its
file, line and source line, which is what you need to decide. Run it with `--map
Old=New` (repeatable) and it applies exactly the policy you stated, to every site
whose flagged identifier is `Old`.

    uv run --no-project fix-ca1720.py --solution src/Foo.slnx                          # report
    uv run --no-project fix-ca1720.py --solution src/Foo.slnx --map intValue=retryCount

A rename covers the parameter's whole scope: the parameter list, the body, and the
`<param name="...">` and `<paramref name="...">` tags in the doc comment above.
Text inside string literals and comments is left alone.

ONLY PARAMETERS ARE RENAMED, and only where the rename cannot leave the scope. These
sites are listed and skipped, each with its reason:

  * a member name (property, method, field, type): every caller would have to
    change, so it is a person's edit, made with the IDE's rename;
  * a `virtual`, `abstract` or `override` member: the base and the overrides must
    agree, or CA1725 fires on the next build;
  * a member with no body (interface, abstract, extern, partial): the declaration
    is not the whole story;
  * a positional `record` parameter: it is also a public property, so the rename
    changes the API;
  * a rename whose new name already appears in the same scope: it would collide.

A caller that passes the old name as a named argument (`Foo(intValue: 3)`) is not
found by the script and fails the rebuild with CS1739.

Usage:
    uv run --no-project fix-ca1720.py --solution src/Foo.slnx [--map Old=New ...] [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from csharp_source import (  # noqa: E402
    Skip, code_mask, find_body, find_open_paren, header_start,
)

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CA1720: Identifier '(?P<name>[^']+)' contains type name",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)

# A member that other code must stay in step with, or whose declaration is not
# the whole story. See the module docstring.
UNSAFE_HEADER = re.compile(r"(?<![\w@])(virtual|abstract|override|extern|partial|record)(?!\w)")
IDENTIFIER = re.compile(r"[A-Za-z_]\w*")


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
    """-> {path: [(line, col, identifier), ...]} bottom-up."""
    sites = {}
    for m in DIAG.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")), m.group("name"))
        )
    return {f: sorted(s, reverse=True) for f, s in sites.items()}


def is_parameter_declaration(text, mask, pos, name):
    """True when the identifier at `pos` sits in a parameter list as `Type name`."""
    end = pos + len(name)
    j = end
    while j < len(text) and text[j] in " \t\r\n":
        j += 1
    if j >= len(text) or text[j] not in ",)=":
        return False
    k = pos - 1
    while k >= 0 and text[k] in " \t\r\n":
        k -= 1
    return k >= 0 and (text[k].isalnum() or text[k] in "_>]?")


def rename_in_text(text, line, col, old, new):
    """Rename the parameter `old` reported at (line, col) to `new`.

    Returns (new_text, doc_hits). Raises Skip, with the reason, when the site is
    not a parameter, or the rename is not safe to make mechanically."""
    if not IDENTIFIER.fullmatch(new):
        raise Skip(f"{new!r} is not a valid identifier")
    lines = text.split("\n")
    if line > len(lines):
        raise Skip("the reported line is past the end of the file")
    pos = sum(len(x) + 1 for x in lines[:line - 1]) + col - 1
    if text[pos:pos + len(old)] != old:
        raise Skip(f"`{old}` is not at the reported position")

    mask = code_mask(text)
    if not is_parameter_declaration(text, mask, pos, old):
        raise Skip("a member name, not a parameter: renaming it changes every caller; "
                   "use the IDE's rename")
    open_idx = find_open_paren(text, mask, pos)
    if open_idx is None:
        raise Skip("not inside a parameter list the script can read")

    start = header_start(text, mask, open_idx)
    header = "".join(ch if mask[start + k] else " " for k, ch in enumerate(text[start:open_idx]))
    unsafe = UNSAFE_HEADER.search(header)
    if unsafe:
        raise Skip(f"`{unsafe.group(1)}` member: the declaration is shared, rename by hand")

    _, _, end = find_body(text, mask, open_idx)

    word = re.compile(r"(?<![\w@.])" + re.escape(new) + r"(?!\w)")
    if any(mask[m.start()] for m in word.finditer(text, open_idx, end)):
        raise Skip(f"`{new}` already appears in this scope")

    uses = re.compile(r"(?<![\w@.])" + re.escape(old) + r"(?!\w)")
    edits = []
    for m in uses.finditer(text, open_idx, end):
        if not mask[m.start()]:
            continue
        after = text[m.end():m.end() + 40].lstrip(" \t\r\n")
        before = text[:m.start()].rstrip(" \t\r\n")
        if after.startswith(":") and not after.startswith("::") and before and before[-1] in "(,":
            continue  # a named argument naming some other method's parameter
        edits.append((m.start(), m.end()))

    doc_hits = 0
    doc = re.compile(r'(<param(?:ref)?\s+name\s*=\s*")' + re.escape(old) + r'(")')
    for m in doc.finditer(text, start, open_idx):
        if text[text.rfind("\n", 0, m.start()) + 1:m.start()].lstrip().startswith("///"):
            edits.append((m.start() + len(m.group(1)), m.end() - len(m.group(2))))
            doc_hits += 1

    for s, e in sorted(edits, reverse=True):
        text = text[:s] + new + text[e:]
    return text, doc_hits


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to build and scan")
    ap.add_argument("--map", action="append", default=[], metavar="Old=New",
                    help="rename policy, e.g. --map intValue=retryCount")
    ap.add_argument("--skip-tests", action="store_true", help="leave test projects untouched")
    ap.add_argument("--dry-run", action="store_true", help="report planned changes, write nothing")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1

    policy = {}
    for entry in args.map:
        old, _, new = (x.strip() for x in entry.partition("="))
        if not old or not new:
            print(f"error: --map wants Old=New, got {entry!r}", file=sys.stderr)
            return 1
        policy[old] = new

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
        print("No CA1720 diagnostics.")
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
        text = raw.decode("utf-8-sig")
        label = label_for(path, solution)
        changed = False

        for line_no, col, name in entries:  # bottom-up, so earlier positions stay valid
            source = text.split("\n")[line_no - 1].strip()
            target = policy.get(name)
            if target is None:
                unmapped.append((label, line_no, name, source))
                continue
            try:
                text, doc_hits = rename_in_text(text, line_no, col, name, target)
            except Skip as why:
                skipped.append((label, line_no, f"{name} -> {target}: {why}"))
                continue
            report.append((label, line_no, name, target, doc_hits, source))
            total += 1
            changed = True

        if changed and not args.dry_run:
            path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))

    verb = "WOULD RENAME" if args.dry_run else "RENAMED"
    for label, line_no, name, target, doc_hits, source in sorted(report):
        print(f"  {verb} {label}:{line_no}  {name} -> {target}"
              f"{f'  (+{doc_hits} doc tag)' if doc_hits else ''}")
        print(f"      {source[:100]}")
    for label, line_no, reason in sorted(skipped):
        print(f"  SKIP {label}:{line_no} -- {reason}")

    if unmapped:
        print(f"\n{len(unmapped)} site(s) with no --map entry -- decide the name per site:")
        for label, line_no, name, source in sorted(unmapped):
            print(f"  {label}:{line_no}  {name}")
            print(f"      {source[:100]}")
        print("\nThen re-run with e.g. --map intValue=retryCount")

    verb = "Would rename" if args.dry_run else "Renamed"
    print(f"\n{verb} {total} parameter(s)   Skipped: {len(skipped)}   Unmapped: {len(unmapped)}")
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
        print("\nCS1739 means a caller passes the old name as a named argument; CS0103 means a")
        print("use inside an interpolated string was not renamed.")
        return 1
    print("PASSED dotnet build -- no errors introduced.")
    print("NOTE: a caller outside this solution that passes the old name as a named argument")
    print("      will no longer compile against it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
