#!/usr/bin/env python3
"""Drop `async` from methods that never `await` (CS1998).

The compiler warns when an `async` method has no `await`, and SonarQube repeats it
as "This async method lacks 'await' operators and will run synchronously":

    Foo.cs(30,28): warning CS1998: This async method lacks 'await' operators and
    will run synchronously. ...

The sites come from the build's diagnostics plus a scan of the source for `async`
methods with no `await`. The scan covers a compiler that does not report CS1998, as the
installed SDK may not, so SonarQube can flag methods a clean local build does not.

The method already runs synchronously; `async` only adds a state machine and turns
every `return x;` into a wrapped result. The script removes the keyword and returns
the finished task by hand:

    async Task Run() { Work(); }              ->  Task Run() { Work(); return Task.CompletedTask; }
    async Task<int> Get() { return 1; }       ->  Task<int> Get() { return Task.FromResult<int>(1); }

THE ONE BEHAVIOUR CHANGE: an exception thrown in the body used to be captured in the
returned task and surfaces at the `await`. Without `async` it is thrown at the
call. A caller that does `var task = Foo(); ...; try { await task; } catch` now sees
it before the `try`. Callers that await at the call site see no difference.

The alternative is to make the method really asynchronous -- await the I/O it
should be awaiting. If this method was meant to do I/O, that is the real fix and a
person's edit; the script only handles methods that have none.

WHAT WILL BE EDITED, AND WHAT WILL NOT. Only a method returning `Task` or `Task<T>`
with a block body, and nothing that makes the rewrite unsafe. Each other site is
listed with its reason:

  * `async void`, `ValueTask` and `IAsyncEnumerable`: no equivalent hand-written
    return, so a person decides;
  * an expression-bodied member (`async Task Run() => Work();`);
  * a body with a lambda, anonymous method or local function, whose `return`
    statements belong to the inner function;
  * a body with `using` or `yield`: a `using` would dispose before the caller
    awaits the task;
  * an async lambda, which the diagnostic reports at the lambda rather than at a
    method name.

Usage:
    uv run --no-project fix-cs1998.py --solution src/Foo.slnx [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
from csharp_comments import is_generated, iter_source_files  # noqa: E402
from csharp_source import Skip, code_mask, find_body, header_start  # noqa: E402

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CS1998:",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)

IDENTIFIER = re.compile(r"[A-Za-z_]\w*")
ASYNC = re.compile(r"(?<![\w@.])async(?!\w)")
RETURN = re.compile(r"(?<![\w@.])return(?!\w)")
BLOCKERS = [
    (re.compile(r"=>"), "a lambda, switch expression or local expression body"),
    (re.compile(r"(?<![\w@.])delegate(?!\w)"), "an anonymous method"),
    (re.compile(r"(?<![\w@.])yield(?!\w)"), "`yield`"),
    (re.compile(r"(?<![\w@.])using\s*[\(\w]"), "a `using`, which would dispose before the caller awaits"),
]
CONTROL = re.compile(
    r"^(?:else\s+)?(?:if|while|for|foreach|switch|catch|using|lock|fixed|unsafe|checked|unchecked|"
    r"try|finally|do|else)\b"
)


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


AWAIT = re.compile(r"(?<![\w@.])await(?!\w)")
METHOD_NAME = re.compile(r"([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*$")


def scan_sites(text):
    """-> [(line, col)] of the name of every `async` method whose body holds no `await`.

    This is the diagnostic found from the source, for a compiler that does not report
    CS1998 (the installed SDK may not), and for any code SonarQube flags that the build
    left silent. A site with an `await` only inside a nested lambda is not listed: the
    rewrite refuses such bodies anyway."""
    mask = code_mask(text)
    code = masked(text, mask, 0, len(text))
    sites = set()
    for m in ASYNC.finditer(code):
        i, angle = m.end(), 0
        while i < len(code):
            c = code[i]
            if c == "<":
                angle += 1
            elif c == ">" and code[i - 1] != "=":
                angle -= 1
            elif angle == 0 and (c in ";{}" or (c == "=" and code[i + 1:i + 2] == ">")):
                i = len(code)
                break
            elif angle == 0 and c == "(":
                break
            i += 1
        if i >= len(code):
            continue
        header = code[m.end():i]
        name = METHOD_NAME.search(header)
        if not name or not header[:name.start()].strip():
            continue  # an async lambda or anonymous method: no return type before a name
        try:
            kind, body_start, end = find_body(text, mask, i)
        except Skip:
            continue
        if AWAIT.search(code[body_start:end]):
            continue
        at = m.end() + name.start(1)
        sites.add((text.count("\n", 0, at) + 1, at - (text.rfind("\n", 0, at) + 1) + 1))
    return sorted(sites, reverse=True)


def masked(text, mask, start, end):
    """text[start:end] with everything that is not code blanked, length preserved."""
    return "".join(c if mask[i] or c in "\r\n" else " "
                   for i, c in enumerate(text[start:end], start))


def statement_end(code, start):
    """Index of the `;` ending the statement that begins at `start` in `code`."""
    depth = 0
    for i in range(start, len(code)):
        c = code[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == ";" and depth == 0:
            return i
    raise Skip("a `return` with no terminating `;`")


def return_type(header):
    """-> inner type text for Task<T>, or None for Task. Raises Skip otherwise."""
    h = re.sub(r"\[[^\]]*\]", " ", header)
    h = ASYNC.sub(" ", h).strip()
    if h.endswith("."):  # explicit interface implementation: IFoo<T>.Name
        h = re.sub(r"\s*[\w.]+(?:<[^>]*>)?\.$", "", h)
    m = re.search(r"((?:[\w.]+\.)?(?:Task|ValueTask))\s*(?:<(?P<t>.*)>)?\s*$", h, re.S)
    if not m:
        raise Skip("the return type is not Task or Task<T> (async void, IAsyncEnumerable, ...)")
    if m.group(1).endswith("ValueTask"):
        raise Skip("ValueTask has no hand-written equivalent to Task.CompletedTask")
    inner = m.group("t")
    return re.sub(r"\s+", " ", inner).strip() if inner is not None else None


def check_body(code):
    """Raise Skip when the body holds anything that makes the rewrite unsafe."""
    for pattern, what in BLOCKERS:
        if pattern.search(code):
            raise Skip(f"the body contains {what}")
    for m in re.finditer(r"\{", code[1:]):
        i = m.start() + 1
        stmt_start = max(code.rfind(";", 0, i), code.rfind("{", 0, i), code.rfind("}", 0, i)) + 1
        clause = code[stmt_start:i].strip()
        if clause.endswith(")") and not CONTROL.match(clause) and " when " not in f" {clause} ":
            raise Skip("the body appears to contain a local function")


def last_statement_returns(code):
    """True when the last statement of the block `code` is a return or throw."""
    inner = code[1:-1].rstrip()
    if not inner.endswith(";"):
        return False
    cut = max(inner.rfind(";", 0, len(inner) - 1), inner.rfind("{"), inner.rfind("}"))
    return bool(re.match(r"(?:return|throw)\b", inner[cut + 1:].strip()))


def remove_async(text, line, col):
    """Return `text` with `async` removed from the method reported at (line, col).
    Raises Skip, with the reason, when the site is not safe to rewrite."""
    lines = text.split("\n")
    if line > len(lines):
        raise Skip("the reported line is past the end of the file")
    pos = sum(len(x) + 1 for x in lines[:line - 1]) + col - 1
    mask = code_mask(text)

    name = IDENTIFIER.match(text, pos)
    if not name:
        raise Skip("not at a method name (an async lambda or anonymous method)")
    i = name.end()
    while i < len(text) and text[i].isspace():
        i += 1
    if i < len(text) and text[i] == "<":  # generic method: skip the type parameters
        depth = 0
        while i < len(text):
            depth += (text[i] == "<") - (text[i] == ">")
            i += 1
            if depth == 0:
                break
        while i < len(text) and text[i].isspace():
            i += 1
    if i >= len(text) or text[i] != "(":
        raise Skip("not at a method name (an async lambda, property or local expression)")
    open_idx = i

    start = header_start(text, mask, open_idx)
    header = masked(text, mask, start, pos)
    keyword = ASYNC.search(header)
    if not keyword:
        raise Skip("no `async` keyword in the declaration")
    inner = return_type(header)

    kind, body_start, end = find_body(text, mask, open_idx)
    if kind == "expression":
        raise Skip("expression-bodied member")
    code = masked(text, mask, body_start, end)
    check_body(code)

    newline = "\r\n" if "\r\n" in text else "\n"
    edits = []  # (start, end, replacement); applied last-first
    for m in RETURN.finditer(code):
        semi = statement_end(code, m.end())
        expr = code[m.end():semi].strip()
        real = text[body_start + m.end():body_start + semi].strip()
        if inner is None:
            if expr:
                raise Skip("a `return` with a value in a Task method")
            replacement = "return Task.CompletedTask;"
        else:
            if not expr:
                raise Skip("a bare `return;` in a Task<T> method")
            replacement = f"return Task.FromResult<{inner}>({real});"
        edits.append((body_start + m.start(), body_start + semi + 1, replacement))

    if inner is None and not last_statement_returns(code):
        brace = end - 1
        line_start = text.rfind("\n", 0, brace) + 1
        before = text[line_start:brace]
        if before.strip() == "":
            edits.append((line_start, line_start,
                          f"{before}    return Task.CompletedTask;{newline}"))
        else:
            gap = "" if text[brace - 1] == " " else " "
            edits.append((brace, brace, f"{gap}return Task.CompletedTask; "))

    kw_start = start + keyword.start()
    kw_end = start + keyword.end()
    while kw_end < len(text) and text[kw_end] in " \t":
        kw_end += 1
    edits.append((kw_start, kw_end, ""))

    for s, e, replacement in sorted(edits, reverse=True):
        text = text[:s] + replacement + text[e:]
    return text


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
    reported = sum(len(v) for v in diagnostics.values())
    for path in iter_source_files(solution.parent):
        text = path.read_bytes().decode("utf-8-sig", errors="replace")
        if is_generated(text):
            continue
        sites = set(diagnostics.get(path.resolve(), [])) | set(scan_sites(text))
        if sites:
            diagnostics[path.resolve()] = sorted(sites, reverse=True)
    found = sum(len(v) for v in diagnostics.values())
    if found > reported:
        print(f"The build reported {reported} CS1998 site(s); the source scan found "
              f"{found - reported} more the compiler did not report.")
    if not diagnostics:
        print("No CS1998 diagnostics.")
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
                text = remove_async(text, line_no, col)
            except Skip as why:
                skipped.append((label, line_no, f"{why}: {source[:60]}"))
                continue
            report.append((label, line_no, source))
            changed = True

        if changed and not args.dry_run:
            path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))

    verb = "WOULD DROP async" if args.dry_run else "DROPPED async"
    for label, line_no, source in sorted(report):
        print(f"  {verb} {label}:{line_no}")
        print(f"      {source[:100]}")
    for label, line_no, reason in sorted(skipped):
        print(f"  SKIP {label}:{line_no} -- {reason}")

    verb = "Would rewrite" if args.dry_run else "Rewrote"
    print(f"\n{verb} {len(report)} method(s)   Skipped: {len(skipped)}")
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
        return 1
    print("PASSED dotnet build -- no errors introduced.")
    print("NOTE: an exception in these bodies is now thrown at the call, not captured in the")
    print("      returned task. Check callers that hold the task before awaiting it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
