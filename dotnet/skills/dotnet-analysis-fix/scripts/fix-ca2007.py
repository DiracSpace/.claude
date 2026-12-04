#!/usr/bin/env python3
"""Add `.ConfigureAwait(false)` to awaited tasks (CA2007).

CA2007 fires on every `await` that does not say what to do about the captured
synchronization context:

    Foo.cs(41,19): warning CA2007: Consider calling ConfigureAwait on the awaited task

The script appends `.ConfigureAwait(false)` to the awaited expression. It is
diagnostic-driven, like fix-ca1305.py: the build reports the line and column, and
the script edits only what the build named.

THIS RULE IS OFTEN NOT WORTH CLEARING. ASP.NET Core and gRPC services have no
synchronization context, so `ConfigureAwait(false)` there changes nothing at run
time and adds noise to every await. The rule earns its keep in libraries that may
be consumed from a UI or legacy ASP.NET thread. If this service is an application,
the better fix is `dotnet_diagnostic.CA2007.severity = none` below the managed
region of the .editorconfig, a `dotnet-analysis-setup` decision. It also does not
clear SonarQube's "async method lacks 'await' operators", which is CS1998; use
fix-cs1998.py for that.

WHAT WILL BE EDITED, AND WHAT WILL NOT:

  * `await expr;` and `(await expr)` get `.ConfigureAwait(false)` on `expr`.
  * `await foreach` and `await using` are skipped: the fix there is
    `.ConfigureAwait(false)` on a different expression, or `WithCancellation`
    chained first, and it is a person's edit.
  * `await Task.Yield()` is skipped: a `YieldAwaitable` has no ConfigureAwait.
  * An awaited expression that is itself part of a larger expression at the top
    level (`await a ?? b`, `await a + b`) is skipped, because where the call
    belongs is ambiguous.

Test projects are edited unless you pass --skip-tests. Test frameworks that install
a synchronization context (xUnit does by default) can behave differently once a
test's awaits stop returning to it.

Usage:
    uv run --no-project fix-ca2007.py --solution src/Foo.slnx [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from csharp_source import Skip, code_mask  # noqa: E402

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CA2007:",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)

AWAIT = re.compile(r"(?<![\w@.])await(?!\w)")
SUFFIX = ".ConfigureAwait(false)"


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
    """-> {path: [(line, col), ...]} bottom-up."""
    sites = {}
    for m in DIAG.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")))
        )
    return {f: sorted(s, reverse=True) for f, s in sites.items()}


def find_await(text, mask, pos):
    """Index of the `await` keyword the diagnostic at `pos` belongs to."""
    if AWAIT.match(text, pos) and mask[pos]:
        return pos
    found = None
    for m in AWAIT.finditer(text, max(0, pos - 300), pos):
        if mask[m.start()]:
            found = m.start()
    if found is None:
        raise Skip("no `await` at the reported position")
    return found


KEYWORD_OPERATOR = re.compile(r"(?:is|as|and|or|switch|when)(?!\w)")


def operand_end(text, mask, start):
    """Index just past the last character of the expression awaited from `start`.

    Raises Skip when the awaited expression is part of a larger one: `await` binds
    tighter than any binary or pattern operator, so the suffix would belong on an
    operand the scan cannot name."""
    larger = Skip("the awaited expression is part of a larger expression")
    depth = 0
    angle = 0  # open generic argument lists at depth 0, as in `Get<int>(1)`
    last = start
    i = start
    n = len(text)
    while i < n:
        c = text[i]
        if not mask[i]:
            if not c.isspace():
                last = i + 1
            i += 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                return last
            depth -= 1
        elif depth == 0:
            prev = text[i - 1] if i > start else " "
            nxt = text[i + 1] if i + 1 < n else ""
            if c == ";" or (c == "," and angle == 0):
                return last
            if c == "<" and (prev.isalnum() or prev == "_") and nxt != "=":
                angle += 1
            elif c == ">" and angle > 0:
                angle -= 1
            elif c in "<>+*/%&|^:=-" or (c == "?" and nxt not in (".", "["))                     or (c == "!" and nxt == "="):
                raise larger
            elif (prev.isspace() or prev == ")") and KEYWORD_OPERATOR.match(text, i):
                raise larger
        if not c.isspace():
            last = i + 1
        i += 1
    raise Skip("could not find the end of the awaited expression")


def add_configure_await(text, line, col):
    """Return `text` with `.ConfigureAwait(false)` added to the await at (line, col).
    Raises Skip, with the reason, when the site is not safe to edit mechanically."""
    lines = text.split("\n")
    if line > len(lines):
        raise Skip("the reported line is past the end of the file")
    pos = sum(len(x) + 1 for x in lines[:line - 1]) + col - 1
    mask = code_mask(text)

    kw = find_await(text, mask, pos)
    start = kw + len("await")
    rest = text[start:start + 40].lstrip()
    if re.match(r"(foreach|using)\b", rest):
        raise Skip("`await foreach` / `await using`: the fix goes on a different expression")
    end = operand_end(text, mask, start)
    operand = text[start:end]
    if operand.rstrip().endswith(")") and re.search(r"ConfigureAwait\s*\([^)]*\)\s*$", operand):
        raise Skip("already calls ConfigureAwait")
    if re.search(r"\bTask\s*\.\s*Yield\s*\(\s*\)\s*$", operand):
        raise Skip("`Task.Yield()` is a YieldAwaitable and has no ConfigureAwait")
    if not operand.strip():
        raise Skip("empty awaited expression")
    return text[:end] + SUFFIX + text[end:]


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

    diagnostics = parse_diagnostics(output)
    if not diagnostics:
        print("No CA2007 diagnostics.")
        return 0

    is_test = re.compile(r"Tests?\b")
    report, skipped = [], []
    filtered = 0

    for path, entries in sorted(diagnostics.items()):
        if args.skip_tests and is_test.search(str(path)):
            filtered += len(entries)
            continue

        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        text = raw.decode("utf-8-sig")
        label = label_for(path, solution)
        changed = False

        for line_no, col in entries:  # bottom-up, so earlier positions stay valid
            source = text.split("\n")[line_no - 1].strip()
            try:
                text = add_configure_await(text, line_no, col)
            except Skip as why:
                skipped.append((label, line_no, f"{why}: {source[:60]}"))
                continue
            report.append((label, line_no, source))
            changed = True

        if changed and not args.dry_run:
            path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))

    verb = "WOULD EDIT" if args.dry_run else "EDITED"
    for label, line_no, source in sorted(report):
        print(f"  {verb} {label}:{line_no}")
        print(f"      {source[:100]}")
    for label, line_no, reason in sorted(skipped):
        print(f"  SKIP {label}:{line_no} -- {reason}")

    verb = "Would add" if args.dry_run else "Added"
    print(f"\n{verb} ConfigureAwait(false) to {len(report)} await(s)   Skipped: {len(skipped)}")
    if filtered:
        print(f"Test projects were excluded by --skip-tests ({filtered} site(s)).")
    if args.dry_run or not report:
        return 0

    print("\nRebuilding to check nothing broke ...")
    output = build(str(solution))[1]
    errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
    if errors:
        print(f"FAILED dotnet build ({len(errors)} error(s)) -- fix these, then re-run:")
        for loc, msg in errors[:40]:
            print(f"  {loc}: {msg}")
        print("\nCS1061 means the awaited type has no ConfigureAwait; revert that site.")
        return 1
    print("PASSED dotnet build -- no errors introduced.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
