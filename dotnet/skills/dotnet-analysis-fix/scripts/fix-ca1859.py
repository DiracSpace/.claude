#!/usr/bin/env python3
"""Change interface-typed locals and fields to the concrete type (CA1859).

CA1859 ("use concrete types when possible for improved performance") fires where a
local or field is declared as an interface but only ever holds one concrete type,
so every call through it pays an interface dispatch it does not need:

    IList<int> items = new List<int>();      ->  List<int> items = new List<int>();

The diagnostic carries everything the edit needs -- it names the symbol, the type
it has and the type it should have -- so this is a one-token replacement at the
reported position:

    Program.cs(9,20): warning CA1859: Change type of variable 'local' from
    'System.Collections.Generic.IList<int>' to 'System.Collections.Generic.List<int>'
    for improved performance

There is no code fixer: `dotnet format {analyzers,style} --diagnostics CA1859`
prints "Unable to fix CA1859. No associated code fix found." (verified, SDK
10.0.400), and Roslyn ships no provider for it, so there is no IDE quick-fix
either. Hence a script.

IS THIS SAFE? The rule's own scope does most of the work: verified on a probe,
CA1859 does NOT fire on public or internal members -- only where the type change
cannot reach an API boundary. Narrowing a local or private field to the concrete
type it already holds is behaviour-preserving, and anything that would not compile
is caught by the rebuild. This is the mildest of the remediation scripts.

IS IT WORTH IT? That is a team call, not a technical one. CA1859 buys micro-
performance at the cost of declaring variables by their concrete type, which is
the opposite of "program to the interface". A team that turned CA1848 off for
readability may want CA1859 off in team-baseline.editorconfig for the same reason
rather than remediated. DiracSpace.Services.Forms has exactly one site.

SKIPPED AND REPORTED, never guessed at:
  * a declaration whose type is not on the identifier's line (the analyzer points
    at the identifier, so a wrapped declaration puts the type out of reach)
  * a source type that does not match the type the diagnostic reported, which
    means the token found is not the one being talked about
  * `parameter`, `property` and `method return` forms -- the message grammar
    allows them, but their edit shape is unverified here, so they are listed for
    a human instead of rewritten

A `using` is added when the concrete type lives in a namespace the file does not
already import (verified case: `IReadOnlyCollection<int>` -> `Collection<int>`
crosses from System.Collections.Generic into System.Collections.ObjectModel).

Usage:
    uv run --no-project fix-ca1859.py --solution src/Foo.slnx [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CA1859: Change (?:type of (?P<kind>\w+)|(?P<ret>return type of method)) "
    r"'(?P<name>[^']+)' from '(?P<from>[^']+)' to '(?P<to>[^']+)'",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)

MODIFIERS = r"(?:public|private|protected|internal|static|readonly|volatile|new|unsafe|required|extern|const)"
DECL_LEAD = re.compile(r"^(?P<indent>\s*)(?P<mods>(?:" + MODIFIERS + r"\s+)*)")
USING_LINE = re.compile(r"^\s*(?:global\s+)?using\s+(?:static\s+)?(?P<ns>[A-Za-z_][\w.]*)\s*;")
NAMESPACE_LINE = re.compile(r"^\s*namespace\b")

# Only these two forms have a verified edit shape; the rest are reported.
FIXABLE_KINDS = {"variable", "field"}

# Namespaces the SDK imports implicitly, so a `using` for them would be redundant
# (and would then be reported by IDE0005). When ImplicitUsings is off, the file
# already imports the namespace it declares the interface from, which is the same
# namespace in every same-namespace narrowing.
IMPLICIT_USINGS = {
    "System", "System.Collections.Generic", "System.IO", "System.Linq",
    "System.Net.Http", "System.Threading", "System.Threading.Tasks",
}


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


def simplify(type_text):
    """`System.Collections.Generic.List<System.Guid>` -> `List<Guid>`.

    Applied to the reported type and to the source token alike, so the two can be
    compared no matter which form the source happens to use."""
    out, token = [], ""
    for ch in type_text:
        if ch in "<>,":
            out.append(token.strip().rsplit(".", 1)[-1])
            out.append(", " if ch == "," else ch)
            token = ""
        else:
            token += ch
    out.append(token.strip().rsplit(".", 1)[-1])
    return "".join(out).strip()


def namespaces_in(type_text):
    """Every namespace the type and its generic arguments come from."""
    found = set()
    for part in re.split(r"[<>,]", type_text):
        part = part.strip().rstrip("[]?")
        if "." in part:
            found.add(part.rsplit(".", 1)[0])
    return found


def label_for(path, solution):
    try:
        return path.relative_to(solution.parent).as_posix()
    except ValueError:
        return str(path)


def parse_diagnostics(output, solution):
    """-> ({path: [(line, col, name, from, to), ...] bottom-up}, [unsupported kinds])."""
    sites, other = {}, set()
    for m in DIAG.finditer(output):
        path = Path(m.group("file")).resolve()
        kind = m.group("kind") or "method return"
        if kind not in FIXABLE_KINDS:
            other.add((label_for(path, solution), int(m.group("line")), kind, m.group("name")))
            continue
        sites.setdefault(path, set()).add((
            int(m.group("line")), int(m.group("col")),
            m.group("name"), m.group("from"), m.group("to"),
        ))
    return ({f: sorted(s, reverse=True) for f, s in sites.items()}, sorted(other))


def plan_edit(line, col, reported_from):
    """-> (start, end, source_type) of the type token, or (None, None, reason)."""
    prefix = line[: col - 1]
    m = DECL_LEAD.match(prefix)
    start = m.end() if m else 0
    source_type = prefix[start:].strip()
    if not source_type:
        return None, None, "type is not on the identifier's line"
    if simplify(source_type) != simplify(reported_from):
        return None, None, (f"source says '{source_type}', diagnostic says "
                            f"'{simplify(reported_from)}' -- not the same token")
    # Trim back to the token itself, leaving the spacing between type and identifier.
    end = start + len(prefix[start:].rstrip())
    return start + (len(prefix[start:]) - len(prefix[start:].lstrip())), end, source_type


def existing_usings(lines):
    return {m.group("ns") for line in lines if (m := USING_LINE.match(line))}


def using_insert_index(lines):
    """After the last top-level using, else above the namespace, else after a BOM
    of leading comments."""
    last_using = -1
    for i, line in enumerate(lines):
        if USING_LINE.match(line):
            last_using = i
        elif NAMESPACE_LINE.match(line) and last_using == -1:
            return i
    return last_using + 1 if last_using >= 0 else 0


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
    code, output = build(str(solution))
    if code != 0:
        errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
        print(f"FAILED dotnet build (exit {code}) -- nothing scanned. Run `dotnet restore` "
              "first, or fix these:", file=sys.stderr)
        for loc, msg in errors[:20] or [("", output.strip()[-1500:])]:
            print(f"  {loc}: {msg}", file=sys.stderr)
        return 1

    diagnostics, other_kinds = parse_diagnostics(output, solution)
    if not diagnostics and not other_kinds:
        print("No CA1859 diagnostics.")
        return 0

    is_test = re.compile(r"Tests?\b")
    report, skipped, added_usings = [], [], []
    total = filtered = 0

    for path, entries in sorted(diagnostics.items()):
        if args.skip_tests and is_test.search(str(path)):
            filtered += len(entries)
            continue

        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        lines = raw.decode("utf-8-sig").split("\n")
        label = label_for(path, solution)
        changed, wanted_namespaces = False, set()

        for line_no, col, name, from_type, to_type in entries:  # bottom-up
            raw_line = lines[line_no - 1]
            line = raw_line.rstrip("\r")
            carriage = raw_line[len(line):]
            start, end, info = plan_edit(line, col, from_type)
            if start is None:
                skipped.append((label, line_no, f"{name}: {info}"))
                continue
            replacement = simplify(to_type)
            lines[line_no - 1] = line[:start] + replacement + line[end:] + carriage
            wanted_namespaces |= namespaces_in(to_type)
            report.append((label, line_no, name, info, replacement))
            changed = True
            total += 1

        if changed:
            have = existing_usings(lines) | IMPLICIT_USINGS
            missing = sorted(ns for ns in wanted_namespaces if ns not in have)
            if missing:
                at = using_insert_index(lines)
                eol = "\r" if lines[0].endswith("\r") else ""
                block = [f"using {ns};{eol}" for ns in missing]
                if at < len(lines) and NAMESPACE_LINE.match(lines[at]):
                    block.append(eol)  # a file with no usings yet: keep them off the namespace
                lines[at:at] = block
                added_usings.extend((label, ns) for ns in missing)
            if not args.dry_run:
                path.write_bytes(
                    (b"\xef\xbb\xbf" if bom else b"") + "\n".join(lines).encode("utf-8")
                )

    verb = "WOULD CHANGE" if args.dry_run else "CHANGED"
    for label, line_no, name, before, after in sorted(report):
        print(f"  {verb} {label}:{line_no}  {name}: {before} -> {after}")
    for label, ns in sorted(set(added_usings)):
        print(f"  {'WOULD ADD' if args.dry_run else 'ADDED'} {label}: using {ns};")
    for label, line_no, reason in sorted(skipped):
        print(f"  SKIP {label}:{line_no} -- {reason}")
    for label, line_no, kind, name in other_kinds:
        print(f"  SKIP {label}:{line_no} -- {kind} '{name}', unverified edit shape; change by hand")

    verb = "Would narrow" if args.dry_run else "Narrowed"
    print(f"\n{verb} {total} declaration(s)   "
          f"Skipped: {len(skipped) + len(other_kinds)}")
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
        if len(errors) > 40:
            print(f"  ... and {len(errors) - 40} more")
        return 1
    print("PASSED dotnet build -- no errors introduced.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
