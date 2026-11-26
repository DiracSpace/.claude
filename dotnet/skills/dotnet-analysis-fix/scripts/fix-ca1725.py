#!/usr/bin/env python3
"""Rename override parameters to match the base declaration (CA1725).

CA1725 fires where an override or interface implementation names a parameter
differently from the member it implements, which breaks named arguments and makes
the two declarations read as unrelated. The diagnostic states both names:

    Job.cs(96,82): warning CA1725: In member ... change parameter name
    orchestration to context in order to match the identifier as it has been
    declared in Task<object?> JobExecutionOrchestrator.ExecuteAsync(...)

THE CLI DOES THE RENAME, and it should: Roslyn's
`ParameterNamesShouldMatchBaseDeclarationFixer` is a real rename engine, so this
script wraps `dotnet format analyzers --diagnostics CA1725` rather than pushing
identifiers around with a regex.

WHAT IT ADDS IS THE GUARD THE FIXER DOES NOT HAVE. The name the base uses may
already mean something else in the override's body, and the fixer does not check:
given

    public override int Execute(string orchestration, int executionContext)
    {
        int input = executionContext * 2;

it renames the parameter to `input` AND rewrites the initializer that reads it,
producing `int input = input * 2;` -- CS0136 and CS0165, a broken build, written
silently with no output and exit code 0 (verified, SDK 10.0.400). This is not
hypothetical: DiracSpace.Services.Forms' only CA1725 member opens with
`Input input = executionContext.GetInput<Input>();` and the analyzer wants that
same parameter renamed to `input`.

So this script finds the sites from `dotnet build`, checks each target name against
the member it would land in, and passes only the clean FILES to the CLI via
`--include`. A file holding even one colliding site is left alone entirely and
reported, because the fix there is to rename the local first -- a person's call.

It also carries the safety rails every CLI-wrapping script here needs: a clean-tree
guard, and a collateral check listing anything `dotnet format` touched beyond the
files it was pointed at.

Usage:
    uv run --no-project fix-ca1725.py --solution src/Foo.slnx [--skip-tests] [--allow-dirty] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CA1725: In member (?P<member>.+?), change parameter name "
    r"(?P<old>\w+) to (?P<new>\w+) in order to match",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)


def run(cmd, cwd=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=cwd)
        return r.returncode, r.stdout + r.stderr
    except subprocess.CalledProcessError as e:
        return e.returncode, (e.stdout or "") + (e.stderr or "")
    except FileNotFoundError:
        return 127, f"command not found: {cmd[0]}"


def build(solution):
    return run(["dotnet", "build", solution, "--no-restore", "--no-incremental",
                "-v", "q", "-nologo"])


def code_part(line):
    """The line with any trailing `//` comment removed, ignoring one inside a
    string or char literal."""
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


def blank_literals(text):
    """Same text with literal CONTENT blanked, so a name inside a message is not
    mistaken for code. Quotes stay, so offsets do not move."""
    out, quote, verbatim, escaped = [], None, False, False
    for i, ch in enumerate(text):
        if quote:
            if escaped:
                escaped = False
                out.append(" ")
            elif ch == "\\" and not verbatim:
                escaped = True
                out.append(" ")
            elif ch == quote:
                quote = None
                out.append(ch)
            else:
                out.append(" ")
        elif ch in "\"'":
            quote, verbatim = ch, text[i - 1: i] == "@"
            out.append(ch)
        else:
            out.append(ch)
    return "".join(out)


def label_for(path, solution):
    try:
        return path.relative_to(solution.parent).as_posix()
    except ValueError:
        return str(path)


def parse_diagnostics(output):
    """-> {path: {declaration line: [(old, new), ...]}}."""
    sites = {}
    for m in DIAG.finditer(output):
        path = Path(m.group("file")).resolve()
        sites.setdefault(path, {}).setdefault(int(m.group("line")), set()).add(
            (m.group("old"), m.group("new"))
        )
    return {f: {ln: sorted(v) for ln, v in members.items()} for f, members in sites.items()}


def member_range(lines, decl_index):
    """-> (first, last) line indices covering the member, or (None, reason)."""
    depth, started = 0, False
    for i in range(decl_index, min(len(lines), decl_index + 800)):
        code = code_part(blank_literals(lines[i]))
        if not started and "=>" in code and "{" not in code:
            for j in range(i, min(len(lines), decl_index + 800)):
                if ";" in code_part(blank_literals(lines[j])):
                    return decl_index, j
            return None, "expression body has no terminating ';'"
        for ch in code:
            if ch == "{":
                depth, started = depth + 1, True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    return decl_index, i
    return None, "could not find the end of the member"


def collisions_for(lines, decl_line, renames):
    """Target names that already mean something inside the member, or a reason the
    member could not be read."""
    span = member_range(lines, decl_line - 1)
    if span[0] is None:
        return None, span[1]
    first, last = span
    body = "\n".join(blank_literals(code_part(l)) for l in lines[first:last + 1])
    olds = {old for old, _ in renames}
    hits = []
    for _old, new in renames:
        if new in olds:
            hits.append(new)  # a swap between the parameters themselves
        elif re.search(r"(?<!\w)" + re.escape(new) + r"(?!\w)", body):
            hits.append(new)
    return sorted(set(hits)), None


def git_dirty(root):
    code, _ = run(["git", "-C", str(root), "rev-parse", "--show-toplevel"])
    if code != 0:
        return None, "not a git repository"
    code, out = run(["git", "-C", str(root), "status", "--porcelain", "--", str(root)])
    if code != 0:
        return None, "git status failed"
    return {line[3:].strip().strip('"') for line in out.splitlines() if line.strip()}, None


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to build and fix")
    ap.add_argument("--skip-tests", action="store_true", help="leave test projects untouched")
    ap.add_argument("--allow-dirty", action="store_true",
                    help="run even with uncommitted changes (their diff will be mixed in)")
    ap.add_argument("--dry-run", action="store_true",
                    help="list the sites and exit; never invokes dotnet format")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1
    root = solution.parent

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
    is_test = re.compile(r"Tests?\b")
    if args.skip_tests:
        diagnostics = {f: v for f, v in diagnostics.items() if not is_test.search(str(f))}
    if not diagnostics:
        print("No CA1725 diagnostics.")
        return 0

    safe_files, blocked, planned = [], [], 0
    for path, members in sorted(diagnostics.items()):
        lines = path.read_bytes().decode("utf-8-sig").split("\n")
        label = label_for(path, solution)
        file_blocked = False
        for decl_line in sorted(members):
            renames = members[decl_line]
            hits, reason = collisions_for(lines, decl_line, renames)
            if reason:
                blocked.append((label, decl_line, reason))
                file_blocked = True
                continue
            if hits:
                blocked.append((label, decl_line, (
                    f"target name{'s' if len(hits) > 1 else ''} "
                    f"{', '.join(repr(h) for h in hits)} already used in this member -- the "
                    "fixer would write `x = x` and break the build; rename that first, by hand")))
                file_blocked = True
                continue
            for old, new in renames:
                print(f"  {'WOULD RENAME' if args.dry_run else 'SITE'} {label}:{decl_line}  "
                      f"{old} -> {new}")
                planned += 1
        if not file_blocked:
            safe_files.append(path)

    for label, line_no, reason in sorted(blocked):
        print(f"  SKIP {label}:{line_no} -- {reason}")

    print(f"\n{'Would rename' if args.dry_run else 'Renaming'} {planned} parameter(s) in "
          f"{len(safe_files)} file(s)   Files skipped for collisions: "
          f"{len(diagnostics) - len(safe_files)}")

    if args.dry_run:
        print("Dry run: `dotnet format` was not invoked (it writes silently, with no output).")
        return 0
    if not safe_files:
        print("Nothing safe to hand to the fixer.")
        return 0

    before, reason = git_dirty(root)
    if before is None:
        print(f"\nClean-tree guard skipped: {reason}.")
        before = set()
    elif before and not args.allow_dirty:
        print(f"\nREFUSING to run: {len(before)} uncommitted change(s) under {root}.",
              file=sys.stderr)
        print("`dotnet format` writes with no output at all, so its edits cannot be told apart\n"
              "from yours afterwards. Commit or stash first, or pass --allow-dirty.",
              file=sys.stderr)
        return 1

    print("\nRunning dotnet format analyzers --diagnostics CA1725 on the safe files ...")
    # --include matches paths RELATIVE to the working directory: absolute paths
    # match nothing and the CLI then silently fixes nothing (verified).
    cmd = ["dotnet", "format", "analyzers", str(solution), "--diagnostics", "CA1725",
           "--severity", "warn", "--no-restore", "--include"]
    cmd.extend(p.relative_to(root).as_posix() for p in safe_files)
    code, output = run(cmd, cwd=str(root))
    if code != 0:
        print(f"FAILED dotnet format (exit {code}):", file=sys.stderr)
        print(output[-4000:], file=sys.stderr)
        return 1
    if "Unable to fix CA1725" in output:
        print("FAILED: the CLI reports no code fix for CA1725 in this SDK.", file=sys.stderr)
        return 1

    print("Rebuilding to check the result ...")
    code, output = build(str(solution))
    errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
    remaining = sum(len(v) for v in parse_diagnostics(output).values())

    after, reason = git_dirty(root)
    if after is not None:
        touched = sorted(after - before)
        expected = {label_for(p, solution) for p in safe_files}
        extra = [t for t in touched if t.replace("\\", "/").split("/")[-1]
                 not in {e.split("/")[-1] for e in expected}]
        print(f"\nCollateral check: {len(touched)} file(s) changed.")
        for rel in extra[:20]:
            print(f"  UNEXPECTED {rel} -- had no CA1725 site; review or "
                  f"`git -C {root} checkout -- {rel}`")

    if errors:
        print(f"\nFAILED dotnet build ({len(errors)} error(s)):")
        for loc, msg in errors[:40]:
            print(f"  {loc}: {msg}")
        print("\nCS0136/CS0165 means a rename collided after all; CS1739 means a caller used the")
        print("old name as a named argument. Fix or revert those files.")
        return 1

    print(f"\nPASSED dotnet build -- CA1725 sites remaining: {remaining} "
          f"(collision-blocked ones stay until a person renames the local).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
