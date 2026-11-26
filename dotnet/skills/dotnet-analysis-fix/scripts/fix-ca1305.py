#!/usr/bin/env python3
"""Remediate culture-sensitive formatting and parsing in one .NET service.

Adds `CultureInfo.InvariantCulture` at call sites whose behaviour otherwise
depends on the ambient `CultureInfo.CurrentCulture`. Two passes:

  1. CA1305 (`Specify IFormatProvider`) and CA1304 (`Specify CultureInfo`) sites
     the compiler reports. The two rules are the same shape -- a culture argument
     added to a reported call -- and word their diagnostic identically, so one
     pass handles both. File, line, column, method name and the target overload
     all come from the build output, so this pass does no analysis of its own --
     it only inserts an argument where told.

  2. `T.TryParse(...)` calls, which CA1305 does not flag at all. (Verified on a
     solution with 33 CA1305 warnings: zero were TryParse.) This pass is pattern
     driven, restricted to types where a provider actually changes behaviour --
     Guid ignores it, Enum and bool have no provider overload.

Both passes are idempotent: a call that already passes a provider is left alone,
so re-running is a no-op. Sites the script cannot place confidently are skipped
and reported rather than guessed at -- run with --dry-run first.

Usage:
    uv run --no-project fix-ca1305.py --solution src/Foo.slnx [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

PROVIDER = "CultureInfo.InvariantCulture"
USING = "using System.Globalization;"

# CA1305 (IFormatProvider) and CA1304 (CultureInfo) are the same shape and word
# their message identically, so one regex covers both:
#   "Foo.cs(17,16): warning CA1305: ... with a call to 'DateOnly.ToString(string, IFormatProvider)'."
#   "Bar.cs(13,26): warning CA1304: ... with a call to 'char.ToLower(char, CultureInfo)'."
DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CA130(?:4|5):.*?with a call to '(?P<overload>[^']+)'",
    re.MULTILINE,
)

TRYPARSE_TYPES = ["int", "long", "short", "byte", "sbyte", "uint", "ulong", "ushort", "decimal", "double", "float", "DateOnly", "TimeOnly", "DateTime", "DateTimeOffset", "TimeSpan"]
TRYPARSE = re.compile(r"\b(?:" + "|".join(TRYPARSE_TYPES) + r")\.TryParse\s*\(")


# --------------------------------------------------------------------------- #
# C# source scanning
# --------------------------------------------------------------------------- #
def skip_literal(text, i):
    """`i` points at a quote character; return the index just past the literal."""
    quote = text[i]
    verbatim = quote == '"' and text[i - 1 : i] == "@"
    i += 1
    while i < len(text):
        if verbatim and text[i : i + 2] == '""' or not verbatim and text[i] == "\\":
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


def offset(text, line, col):
    """Walk real newlines: splitlines()+1 under-counts by one char per CRLF line."""
    i = 0
    for _ in range(line - 1):
        i = text.index("\n", i) + 1
    return i + col - 1


def add_using(text):
    if re.search(r"^\s*(global\s+)?using\s+System\.Globalization\s*;", text, re.MULTILINE):
        return text
    # [^\S\n]* not \s* -- the latter greedily swallows blank lines and lands past them.
    usings = list(re.finditer(r"^using\s+[^;]+;[^\S\n]*$", text, re.MULTILINE))
    at = usings[-1].end() if usings else 0
    return text[:at] + ("\n" if usings else "") + USING + ("" if usings else "\n") + text[at:]


# --------------------------------------------------------------------------- #
# Pass 1 -- compiler-reported CA1305 sites
# --------------------------------------------------------------------------- #
def build(solution):
    r = subprocess.run(
        ["dotnet", "build", solution, "--no-restore", "--no-incremental", "-v", "q", "-nologo"],
        capture_output=True, text=True, check=True
    )
    return r.stdout + r.stderr


def parse_diagnostics(output):
    """-> {resolved path: [(line, col, method, provider_first), ...]} deduped."""
    sites = {}
    for m in DIAG.finditer(output):
        name, _, params = m.group("overload").partition("(")
        # Provider-first only matters when other params follow it (StringBuilder.Append).
        # A lone `(IFormatProvider)` / `(CultureInfo)` overload is just an empty arg
        # list to fill -- e.g. CA1304's `string.ToUpper(CultureInfo)`.
        first = params.lstrip().startswith(("IFormatProvider", "CultureInfo")) and "," in params
        entry = (int(m.group("line")), int(m.group("col")), name.rsplit(".", 1)[-1], first)
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(entry)
    return {f: sorted(s, reverse=True) for f, s in sites.items()}  # bottom-up


def ca1305_pass(text, entries, name):
    fixed_, notes = 0, []
    for line, col, method, provider_first in entries:  # bottom-up: offsets stay valid
        start = offset(text, line, col)
        # Bound the search: the call starts at the reported column, so a distant
        # match means our position is wrong. Skip loudly rather than edit blind.
        m = re.compile(re.escape(method) + r"\s*\(").search(text, start, start + 400)
        if not m:
            notes.append(f"  SKIP {name}:{line} {method} -- call not found at reported column")
            continue
        open_i = m.end() - 1
        close_i = match_paren(text, open_i)
        if close_i is None:
            notes.append(f"  SKIP {name}:{line} {method} -- unbalanced parens")
            continue
        empty = not text[open_i + 1 : close_i].strip()
        if provider_first:
            # e.g. StringBuilder.Append(IFormatProvider, ref AppendInterpolatedStringHandler)
            at, insert = open_i + 1, PROVIDER + ("" if empty else ", ")
        else:
            at, insert = close_i, (PROVIDER if empty else ", " + PROVIDER)
        text = text[:at] + insert + text[at:]
        fixed_ += 1
    return text, fixed_, notes


# --------------------------------------------------------------------------- #
# Pass 2 -- TryParse, which CA1305 never reports
# --------------------------------------------------------------------------- #
def tryparse_pass(text, name):
    fixed_, notes = 0, []
    for m in reversed(list(TRYPARSE.finditer(text))):  # bottom-up
        open_i = m.end() - 1
        close_i = match_paren(text, open_i)
        if close_i is None:
            continue
        args = split_args(text, open_i, close_i)
        # Exactly (value, out result). Anything longer already carries a
        # NumberStyles/IFormatProvider, so it is correct or deliberate.
        if len(args) != 2:
            continue
        out_start, out_end = args[-1]
        if not text[out_start:out_end].lstrip().startswith("out "):
            continue
        line = text.count("\n", 0, m.start()) + 1
        text = text[:out_start] + " " + PROVIDER + "," + text[out_start:]
        notes.append(f"  tryparse {name}:{line}")
        fixed_ += 1
    return text, fixed_, notes


# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to build and scan")
    ap.add_argument("--skip-tests", action="store_true", help="leave test projects untouched")
    ap.add_argument("--dry-run", action="store_true", help="report planned changes, write nothing")
    ap.add_argument("--skip-tryparse", action="store_true", help="run only the CA1305 pass")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1
    root = solution.parent

    print(f"Building {solution.name} ...")
    diagnostics = parse_diagnostics(build(str(solution)))

    targets = set(diagnostics)
    if not args.skip_tryparse:
        targets |= {
            p.resolve() for p in root.rglob("*.cs")
            if not {"obj", "bin"} & set(p.parts)
        }

    is_test = re.compile(r"Tests?\b")
    ca_total = tp_total = skipped = 0
    changed = []

    for path in sorted(targets):
        entries = diagnostics.get(path, [])
        if args.skip_tests and is_test.search(str(path)):
            skipped += len(entries)
            continue

        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")  # preserve it; else every file's line 1 churns
        text = original = raw.decode("utf-8-sig")
        notes = []

        text, n_ca, ca_notes = ca1305_pass(text, entries, path.name)
        notes += ca_notes
        n_tp = 0
        if not args.skip_tryparse:
            text, n_tp, tp_notes = tryparse_pass(text, path.name)
            notes += tp_notes

        skipped += len(ca_notes)
        ca_total += n_ca
        tp_total += n_tp

        if text != original:
            text = add_using(text)
            changed.append(f"{path.name}  (CA1304/5 {n_ca}, TryParse {n_tp})")
            if not args.dry_run:
                path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
        for n in notes:
            if n.lstrip().startswith("SKIP"):
                print(n)

    verb = "Would fix" if args.dry_run else "Fixed"
    for c in changed:
        print(f"  {'WOULD FIX' if args.dry_run else 'FIXED'} {c}")
    print(f"\n{verb}: {ca_total} CA1304/5, {tp_total} TryParse   Skipped: {skipped}")
    if args.skip_tests:
        print("Test projects were excluded by --skip-tests.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
