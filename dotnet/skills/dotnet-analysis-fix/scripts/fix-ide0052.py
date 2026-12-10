#!/usr/bin/env python3
"""Remove private fields whose assigned value is never read (IDE0052).

Diagnostic-driven, like fix-ide0044.py: IDE0052 reports the file, line and column
of the member IDENTIFIER. Unlike the insert-style scripts beside it, the fix is a
DELETION -- the field declaration plus every assignment to it -- so the script is
deliberately conservative and skips anything it cannot prove is inert.

THE .NET CLI CANNOT DO THIS ONE. Verified on SDK 10.0.400, both subcommands:

    dotnet format analyzers --diagnostics IDE0052   ->  "Unable to fix IDE0052.
    dotnet format style     --diagnostics IDE0052        No associated code fix found."
                                                        exit 0, nothing written

Reflecting over every fix-bearing assembly the SDK ships turns up 337 fixable
diagnostic ids and IDE0052 is not one of them, so there is no IDE quick-fix either.
IDE0051's fixer does exist and does delete the member. Worse, `--verify-no-changes`
is not a usable check: on DiracSpace.Services.Forms it exits 0 and reports nothing while
`dotnet build` reports 14 IDE0052 sites in the same tree. `dotnet build` is the only
source of truth for this rule, which is why this script drives off it.

WHAT IT REMOVES (all of these must hold, else the site is skipped and printed):
  * one declarator on its own line, terminated with `;` on that line
  * every other reference to the field is a whole-line assignment
    `[this.]_field = <inert>;` -- an inert right-hand side being a literal, an
    identifier/member chain, `default`, `[]`, or `new T()` with no arguments
  * no attribute or doc comment on, or immediately above, the declaration, and
    the enclosing type is not `partial`

WHAT IT NEVER TOUCHES, because there the fix is a judgement call:
  * `Private property 'X' can be converted to a method as its get accessor is
    never invoked` -- same rule ID, different message, different fix
  * `_field = x ?? throw new ArgumentNullException(...)` -- deleting that would
    delete a guard clause
  * `_field++`, `_field += x` -- write-only per the analyzer, but not a plain
    assignment statement
  * `[JsonInclude] private int _n;` -- IDE0052 fires on attributed fields too
    (verified), and there the analyzer is simply wrong: the attribute is the
    contract, so deleting the field changes serialization behaviour
  * constructor parameters left unused by a removal -- they are reported, never
    removed, because dropping one changes the constructor signature and breaks
    explicit call sites and DI registrations the analyzer never looked at

TRIAGE, NOT JUST A COUNT. An unread `ILogger<T>` is boilerplate: something was
injected out of habit. An unread repository or dispatcher is a different claim --
a dependency the code was supposed to use and does not -- so the missing usage may
be the real bug and deleting the field hides it. `--dry-run` labels every site
accordingly, and BY DEFAULT ONLY THE LOGGERS ARE DELETED. Everything else is
reported for review, because the analyzer's claim there is that a handler asked
for a dependency and never used it -- which can just as easily mean a missing call
as a dead field, and no line-editor can tell those apart. `--include-dependencies`
opts into deleting them once a person has read the list.

Usage:
    uv run --no-project fix-ide0052.py --solution src/Foo.slnx [--include-dependencies] [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning IDE0052: (?P<msg>[^\[]*)",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)

# The property form of IDE0052 words itself differently and wants a different fix.
PROPERTY_MSG = re.compile(r"^Private property .* can be converted to a method")

MODIFIERS = r"(?:public|private|protected|internal|static|readonly|volatile|new|unsafe|required|extern)"
DECL_LEAD = re.compile(r"^(?P<indent>\s*)(?P<mods>(?:" + MODIFIERS + r"\s+)*)")
TYPE_DECL = re.compile(r"\b(?:class|struct|record|interface)\b")

# A right-hand side that can be deleted without deleting behaviour: a literal, an
# identifier/member chain, `default`, a collection expression, or an argument-less
# allocation. Anything with a call, a `throw`, or an operator is excluded on
# purpose -- see the module docstring.
INERT_RHS = re.compile(
    r"""^(?:
        null | true | false | default
      | \[\s*\]
      | @?"[^"\\]*"
      | '[^'\\]'
      | -?\d[\w.]*
      | new\s*[\w.<>,\s\[\]?]*\(\s*\)
      | [A-Za-z_]\w*(?:\??\.[A-Za-z_]\w*)*
    )$""",
    re.VERBOSE,
)

LOGGER_TYPE = re.compile(r"\bILogger(?:Factory|Provider)?\b")


def code_part(line):
    """The line with any trailing `//` comment removed, ignoring a `//` that sits
    inside a string or char literal (`private string _u = "http://x";`)."""
    quote, verbatim, escaped = None, False, False
    for i, ch in enumerate(line):
        if escaped:
            escaped = False
        elif quote:
            if ch == "\\" and not verbatim:
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in "\"'":
            quote, verbatim = ch, line[i - 1: i] == "@"
        elif ch == "/" and line[i + 1: i + 2] == "/":
            return line[:i]
    return line


def label_for(path, solution):
    """Two projects in one solution can hold files with the same name (verified:
    DiracSpace.Services.Forms has two GetPagedFormsQuery.cs), so the report has to carry
    the path, not the basename."""
    try:
        return path.relative_to(solution.parent).as_posix()
    except ValueError:
        return str(path)


def block_comment_lines(lines):
    """Indices of lines touched by a `/* ... */` region.

    Used only to LABEL a skip, never to permit a removal: a field referenced from
    commented-out code really is unread, but the comment is usually pending work
    (a TODO block that still names the dependency it will need), so deleting the
    field would quietly sabotage it. That call belongs to a person."""
    inside, marked = False, set()
    for i, raw in enumerate(lines):
        if inside:
            marked.add(i)
        quote, verbatim, escaped = None, False, False
        j = 0
        while j < len(raw):
            ch, nxt = raw[j], raw[j + 1: j + 2]
            if inside:
                if ch == "*" and nxt == "/":
                    inside, j = False, j + 1
            elif escaped:
                escaped = False
            elif quote:
                if ch == "\\" and not verbatim:
                    escaped = True
                elif ch == quote:
                    quote = None
            elif ch in "\"'":
                quote, verbatim = ch, raw[j - 1: j] == "@"
            elif ch == "/" and nxt == "/":
                break
            elif ch == "/" and nxt == "*":
                inside, j = True, j + 1
                marked.add(i)
            j += 1
    return marked


def has_top_level_comma(text):
    """A comma outside brackets -- i.e. a second declarator (`string _a, _b;`)
    rather than a generic argument (`Dictionary<string, int> _map;`)."""
    depth = 0
    for ch in text:
        if ch in "<([{":
            depth += 1
        elif ch in ">)]}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            return True
    return False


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


def parse_diagnostics(output, solution):
    """-> ({resolved path: [(line, col), ...] bottom-up}, [property-form sites])."""
    sites, properties = {}, set()
    for m in DIAG.finditer(output):
        path = Path(m.group("file")).resolve()
        if PROPERTY_MSG.match(m.group("msg").strip()):
            properties.add((label_for(path, solution), int(m.group("line")),
                            m.group("msg").strip()))
            continue
        sites.setdefault(path, set()).add((int(m.group("line")), int(m.group("col"))))
    return ({f: sorted(s, reverse=True) for f, s in sites.items()}, sorted(properties))


def enclosing_type_is_partial(lines, decl_index):
    """Nearest type declaration above the field. A partial type can be assigned
    from another file, which this file-local scan would never see."""
    for i in range(decl_index, -1, -1):
        if TYPE_DECL.search(lines[i]):
            return "partial" in code_part(lines[i])
    return False


def declaration_parts(line, col):
    """-> (type_text, None), or (None, reason) if this declaration is off limits."""
    prefix = line[: col - 1]
    if "const" in prefix.split():
        return None, "const field"
    if "[" in prefix:
        return None, "attribute on the declaration line"
    m = DECL_LEAD.match(prefix)
    type_text = prefix[m.end():].strip() if m else ""
    if not type_text:
        return None, "type not on the identifier's line"
    return type_text, None


def plan_removal(lines, line_no, col, field, commented):
    """-> (line indices to delete, type text, freed identifiers)
       or (None, reason, None) when the site cannot be removed safely."""
    decl_index = line_no - 1
    decl = code_part(lines[decl_index].rstrip("\r")).rstrip()
    if not decl.endswith(";"):
        return None, "declaration does not end on the identifier's line", None

    type_text, reason = declaration_parts(decl, col)
    if reason:
        return None, reason, None
    # A comma either side of the identifier means a second declarator shares this
    # declaration, so deleting the line would delete a field nobody reported.
    if has_top_level_comma(decl.strip().removesuffix(";")):
        return None, "multiple declarators on one line", None

    above = code_part(lines[decl_index - 1]).strip() if decl_index else ""
    if above.startswith(("///", "/*", "*")) or (above.startswith("[") and above.endswith("]")):
        return None, "attribute or doc comment immediately above", None
    if enclosing_type_is_partial(lines, decl_index):
        return None, "enclosing type is partial", None

    # An initializer on the declaration itself has to be inert too.
    init = re.match(r".*\b" + re.escape(field) + r"\s*=\s*(?P<rhs>.+);$", decl)
    if init and not INERT_RHS.match(init.group("rhs").strip()):
        return None, f"declaration initializer is not inert: {init.group('rhs').strip()[:60]}", None

    # Every other mention of the field must be a plain assignment statement;
    # anything else still reads it, and removal would not compile.
    occurrence = re.compile(r"(?<!\w)" + re.escape(field) + r"(?!\w)")
    assignment = re.compile(r"^(?:this\.)?" + re.escape(field) + r"\s*=\s*(?P<rhs>.+);$")
    doomed, freed = [decl_index], []
    for i, raw in enumerate(lines):
        if i == decl_index or not occurrence.search(code_part(raw)):
            continue
        stmt = code_part(raw.rstrip("\r")).strip()
        m = assignment.match(stmt)
        if not m:
            if i in commented:
                return None, (f"referenced only from commented-out code (line {i + 1}) -- "
                              "decide by hand, the dependency may be pending work"), None
            return None, f"line {i + 1} is not a plain assignment: {stmt[:60]}", None
        rhs = m.group("rhs").strip()
        if not INERT_RHS.match(rhs):
            return None, f"line {i + 1} assigns a non-inert value: {rhs[:60]}", None
        doomed.append(i)
        if re.fullmatch(r"[A-Za-z_]\w*", rhs):
            freed.append(rhs)
    return doomed, type_text, freed


def now_unused(lines, doomed, names):
    """Identifiers used only by the assignments being deleted -- reported, never
    removed. One remaining use is the parameter list itself."""
    out = []
    for name in names:
        pattern = re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)")
        uses = sum(
            1 for i, raw in enumerate(lines)
            if i not in doomed and pattern.search(code_part(raw))
        )
        if uses <= 1:
            out.append(name)
    return out


def collapse_blanks(lines, boundaries):
    """Drop a blank line only where a deletion created a doubled one."""
    keep, prev_blank = [], False
    for i, raw in enumerate(lines):
        blank = not raw.strip()
        if blank and prev_blank and i in boundaries:
            continue
        keep.append(raw)
        prev_blank = blank
    return keep


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to build and scan")
    ap.add_argument("--include-dependencies", action="store_true",
                    help="also delete unread non-logger fields (review the dry run first)")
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
        # Without this, a failed build parses as zero diagnostics and the script
        # would report "nothing to do" on a tree it never actually analysed.
        errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
        print(f"FAILED dotnet build (exit {code}) -- nothing scanned. Run `dotnet restore` "
              "first, or fix these:", file=sys.stderr)
        for loc, msg in errors[:20] or [("", output.strip()[-1500:])]:
            print(f"  {loc}: {msg}", file=sys.stderr)
        return 1

    diagnostics, properties = parse_diagnostics(output, solution)
    if not diagnostics and not properties:
        print("No IDE0052 diagnostics.")
        return 0

    is_test = re.compile(r"Tests?\b")
    removed, skipped, freed_params = [], [], []
    total = filtered = 0

    for path, entries in sorted(diagnostics.items()):
        if args.skip_tests and is_test.search(str(path)):
            filtered += len(entries)
            continue

        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")  # preserve it; else line 1 churns
        lines = raw.decode("utf-8-sig").split("\n")
        commented = block_comment_lines(lines)
        label = label_for(path, solution)
        doomed_all, boundaries = set(), set()

        for line_no, col in entries:  # bottom-up: indices stay valid until the write
            named = re.match(r"[A-Za-z_]\w*", lines[line_no - 1][col - 1:])
            if not named:
                skipped.append((label, line_no, "no identifier at the reported column"))
                continue
            field = named.group(0)
            doomed, info, freed = plan_removal(lines, line_no, col, field, commented)
            if doomed is None:
                skipped.append((label, line_no, info))
                continue
            is_logger = bool(LOGGER_TYPE.search(info))
            if not is_logger and not args.include_dependencies:
                skipped.append((label, line_no, (
                    f"injected dependency ({info}) -- review by hand; the missing usage may be "
                    "the real bug. Pass --include-dependencies to delete it anyway")))
                continue
            doomed_all.update(doomed)
            boundaries.add(min(doomed))
            removed.append((label, line_no, info, field, len(doomed) - 1, is_logger))
            freed_params.extend((label, field, p) for p in now_unused(lines, doomed, freed))
            total += 1

        if doomed_all and not args.dry_run:
            kept = [l for i, l in enumerate(lines) if i not in doomed_all]
            # Re-index the boundaries against the shortened list before collapsing.
            shifted = {i - sum(1 for d in doomed_all if d < i) for i in boundaries}
            path.write_bytes(
                (b"\xef\xbb\xbf" if bom else b"")
                + "\n".join(collapse_blanks(kept, shifted)).encode("utf-8")
            )

    verb = "WOULD REMOVE" if args.dry_run else "REMOVED"
    for name, line_no, type_text, field, assignments, is_logger in sorted(removed):
        verdict = ("logging boilerplate -- safe" if is_logger else
                   "injected dependency -- confirm the missing usage is not the real bug")
        print(f"  {verb} {name}:{line_no}  {type_text} {field}  (+{assignments} assignment(s))")
        print(f"      {verdict}")

    for name, line_no, reason in sorted(skipped):
        print(f"  SKIP {name}:{line_no} -- {reason}")

    for name, line_no, msg in properties:
        print(f"  SKIP {name}:{line_no} -- property form, decide by hand: {msg}")

    if freed_params:
        print("\nConstructor parameters left unused (NOT removed -- changing the signature")
        print("breaks explicit call sites and DI registrations):")
        for name, field, param in sorted(set(freed_params)):
            print(f"  {name}: '{param}' (was assigned to {field})")

    verb = "Would remove" if args.dry_run else "Removed"
    print(f"\n{verb} {total} field(s)   Skipped: {len(skipped) + len(properties)}")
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
    print("NOTE: this deleted code. Review the diff -- a field the analyzer calls unread")
    print("      can still be the sign of an unfinished code path.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
