#!/usr/bin/env python3
"""Forward CancellationToken to calls that accept one (CA2016).

CA2016 fires where a method receives a CancellationToken and calls something that
takes one without passing it, so cancellation stops propagating at that call:

    await Task.Delay(5);                  ->  await Task.Delay(5, cancellationToken);
    await repo.ProcessAsync(item);        ->  await repo.ProcessAsync(item, cancellationToken);

THE CLI CAN FIX THIS RULE, BUT ONLY WHERE IT SEES IT. Roslyn ships
`CSharpForwardCancellationTokenToInvocationsFixer`, and on a minimal probe
`dotnet format analyzers --diagnostics CA2016` rewrites the call correctly
(verified, SDK 10.0.400). On a real project it is a different story: measured on a
151-file project the same command reports "Running 1 analyzers", then "Fixing
diagnostics... Complete in 1ms" and "Formatted 0 of 151 files" -- it loads the
right analyzer and resolves zero diagnostics from it, exits 0, and writes nothing.
That is the same silent blindness this skill has measured for CA1822, CA1309 and
IDE0052 detection, and it is why the edit is done here instead: `dotnet build` sees
every site at any project size.

The edit is an argument append, driven entirely off build output: CA2016 reports
the position of the invocation plus the token parameter's name and the target
method's name, so nothing is inferred. The token goes last, which is the .NET
convention for it. When a target's token parameter is NOT last, the append is
wrong and the post-apply rebuild reports it -- that is the intended failure mode.

Skipped and reported rather than guessed at: a call using named arguments (a
positional append after a named argument does not compile, and the target's own
parameter name is not in the diagnostic), a comment inside the argument list (the
insertion point would land inside it), a call whose parens do not balance, and a
call not found at the reported column.

REVIEW THE RESULT. Forwarding a token is usually right and is what the parameter
is for, but it is a behaviour change: a call that previously ran to completion can
now be cancelled mid-flight. Where that is wrong -- a cleanup or audit write that
must finish -- the correct fix is `CancellationToken.None` passed explicitly, which
the analyzer also accepts and this script will not choose for you.

Usage:
    uv run --no-project fix-ca2016.py --solution src/Foo.slnx [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CA2016: Forward the '(?P<param>[^']+)' parameter to the '(?P<method>[^']+)' method",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)
NAMED_ARG = re.compile(r"^[A-Za-z_]\w*\s*:(?!:)")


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


def parse_diagnostics(output):
    """-> {resolved path: [(line, col, param, method), ...]} deduped and sorted."""
    sites = {}
    for m in DIAG.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")), m.group("param"), m.group("method"))
        )
    return {f: sorted(s) for f, s in sites.items()}


def skip_literal(text, i):
    """`i` points at a quote character; return the index just past the literal."""
    quote = text[i]
    verbatim = quote == '"' and text[i - 1: i] == "@"
    i += 1
    while i < len(text):
        if verbatim and text[i: i + 2] == '""' or not verbatim and text[i] == "\\":
            i += 2
        elif text[i] == quote:
            return i + 1
        else:
            i += 1
    return i


def match_paren(text, open_i):
    """Index of the ')' closing the '(' at `open_i`, or None."""
    i, depth = open_i + 1, 1
    while i < len(text):
        c = text[i]
        if c in "\"'":
            i = skip_literal(text, i)
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    return None


def split_args(text, open_i, close_i):
    """Top-level argument spans between the parens, as (start, end) pairs."""
    args, depth, start, i = [], 0, open_i + 1, open_i + 1
    while i < close_i:
        c = text[i]
        if c in "\"'":
            i = skip_literal(text, i)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            args.append((start, i))
            start = i + 1
        i += 1
    if text[start:close_i].strip():
        args.append((start, close_i))
    return args


def has_comment(text, open_i, close_i):
    """True if a // or /* appears between the parens outside a literal."""
    i = open_i + 1
    while i < close_i:
        if text[i] in "\"'":
            i = skip_literal(text, i)
            continue
        if text[i] == "/" and text[i + 1: i + 2] in ("/", "*"):
            return True
        i += 1
    return False


def offset(text, line, col):
    """Walk real newlines: splitlines()+1 under-counts by one char per CRLF line."""
    i = 0
    for _ in range(line - 1):
        i = text.index("\n", i) + 1
    return i + col - 1


def forward_pass(text, entries, name):
    """Append the token argument at each reported site. `entries` is sorted; walk it
    bottom-up so the offsets of earlier sites stay valid after each edit.
    -> (text, applied, notes) where `applied` holds the entries actually edited."""
    applied, notes = [], []
    for line, col, param, method in reversed(entries):
        start = offset(text, line, col)
        # The invocation starts at the reported column, so bound the search: a
        # distant match means our position is wrong. Skip loudly, never edit blind.
        m = re.compile(r"\b" + re.escape(method) + r"\s*(?:<[^()]*?>\s*)?\(").search(
            text, start, start + 400
        )
        if not m:
            notes.append(f"  SKIP {name}:{line} {method}() -- call not found at reported column")
            continue
        open_i = m.end() - 1
        close_i = match_paren(text, open_i)
        if close_i is None:
            notes.append(f"  SKIP {name}:{line} {method}() -- unbalanced parens")
            continue
        if has_comment(text, open_i, close_i):
            notes.append(f"  SKIP {name}:{line} {method}() -- comment inside the argument "
                         "list; the append would land inside it")
            continue

        args = split_args(text, open_i, close_i)
        if any(NAMED_ARG.match(text[s:e].strip()) for s, e in args):
            notes.append(f"  SKIP {name}:{line} {method}() -- named argument in the call; a "
                         "positional append would not compile")
            continue

        if args:
            # Trim back over trailing whitespace so the token follows the last
            # argument rather than the closing paren on a wrapped call.
            end = args[-1][1]
            while end > args[-1][0] and text[end - 1].isspace():
                end -= 1
            text = text[:end] + f", {param}" + text[end:]
        else:
            text = text[:open_i + 1] + param + text[open_i + 1:]
        applied.append((line, param, method))
    return text, applied, notes


def label_for(path, solution):
    try:
        return path.relative_to(solution.parent).as_posix()
    except ValueError:
        return str(path)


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
    is_test = re.compile(r"Tests?\b")
    if args.skip_tests:
        diagnostics = {f: v for f, v in diagnostics.items() if not is_test.search(str(f))}
    if not diagnostics:
        print("No CA2016 diagnostics.")
        return 0

    total, skipped = 0, 0
    for path, entries in sorted(diagnostics.items()):
        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        text = original = raw.decode("utf-8-sig")
        label = label_for(path, solution)

        text, applied, notes = forward_pass(text, entries, label)
        for line, param, method in sorted(applied):
            print(f"  {'WOULD FORWARD' if args.dry_run else 'FORWARDED'} {label}:{line}  "
                  f"'{param}' -> {method}()")
        for note in notes:
            print(note)
        total += len(applied)
        skipped += len(notes)

        if text != original and not args.dry_run:
            path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))

    verb = "Would forward" if args.dry_run else "Forwarded"
    print(f"\n{verb} {total} token(s)   Skipped: {skipped}")
    if args.dry_run or not total:
        return 0

    print("\nRebuilding to check nothing broke ...")
    output = build(str(solution))[1]
    errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
    remaining = sum(len(v) for v in parse_diagnostics(output).values())
    if errors:
        print(f"FAILED dotnet build ({len(errors)} error(s)) -- fix these, then re-run:")
        for loc, msg in errors[:40]:
            print(f"  {loc}: {msg}")
        if len(errors) > 40:
            print(f"  ... and {len(errors) - 40} more")
        print("\nCS1503/CS1739 here means the target's token parameter is not last, so the")
        print("append landed in the wrong position; pass it by name at that call site.")
        return 1

    print(f"PASSED dotnet build -- CA2016 sites remaining: {remaining}.")
    print("NOTE: forwarding a token is a behaviour change -- those calls can now be cancelled")
    print("      mid-flight. Where a call must finish, pass CancellationToken.None explicitly.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
