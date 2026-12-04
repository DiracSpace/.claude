#!/usr/bin/env python3
r"""Convert runtime Regex construction to [GeneratedRegex] (SYSLIB1045).

SYSLIB1045 is the one actionable diagnostic in the regex source-generation family
(SYSLIB1040-1045): it points at a `Regex` built at run time from a constant pattern
and says the implementation could be generated at compile time instead.

    private static readonly Regex _kebab = new(@"([a-z0-9])([A-Z])", RegexOptions.Compiled);
    public static bool IsDigits(string s) => Regex.IsMatch(s, @"^\d+$");

becomes, with the type made `partial` and a generated member added:

    private static readonly Regex _kebab = MyRegex();
    public static bool IsDigits(string s) => MyRegex1().IsMatch(s);

    [GeneratedRegex(@"([a-z0-9])([A-Z])", RegexOptions.Compiled)]
    private static partial Regex MyRegex();

THE CLI OWNS THE TRANSFORMATION. `dotnet format analyzers --diagnostics SYSLIB1045`
invokes the official fixer, which handles both the field and the static-call shape,
makes the enclosing type partial, and adds the partial method. Verified end to end
on SDK 10.0.400. This script exists for three reasons the bare CLI gets wrong:

1. IT FIXES ONE SITE PER FILE PER PASS. On a file with four regex fields --
   DiracSpace.Services.Forms' StringExtensions.cs is exactly that -- a single invocation
   converts one and leaves three, exits 0, and prints nothing. Anyone running the
   command once would reasonably believe the file was done. This script loops until
   a pass changes nothing (five rounds for five sites, measured).
2. NO SEVERITY CHANGE IS NEEDED, and knowing that avoids a pointless edit to the
   team baseline: SYSLIB1045's default severity is suggestion, so `dotnet build`
   never reports it at any level dotnet-analysis-setup configures -- but `--severity info`
   picks it up with no `.editorconfig` entry at all (verified).
3. IT WRITES SILENTLY, so this adds the clean-tree guard and collateral check the
   other CLI-wrapping scripts here carry.

`--dry-run` CANNOT BE AUTHORITATIVE, and says so. `--verify-no-changes` reports
nothing for this rule (exit 0, no output, verified), and no build reports it either,
so there is no way to enumerate the sites without letting the fixer run. The dry run
falls back to a textual candidate scan -- constant-pattern `new Regex(...)` and
`Regex.Static(...)` calls -- which is a hint, not the analyzer's verdict.

AFTER RUNNING, TWO THINGS WANT A HUMAN:

  * The generated methods are named `MyRegex`, `MyRegex1`, `MyRegex2`, ... The
    fixer has no better idea; `KebabRegex`, `SeparatorsRegex` and so on read far
    better, and renaming them is safe and local.
  * `RegexOptions.Compiled` is carried into the attribute verbatim. It described
    how to build the regex at run time, and the implementation is now emitted at
    compile time, so it is worth deciding whether to keep it. No warning is emitted
    about it either way (verified).

Usage:
    uv run --no-project fix-syslib1045.py --solution src/Foo.slnx [--allow-dirty] [--max-rounds N] [--dry-run]
"""
import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)
GENERATED_ATTR = re.compile(r"\[GeneratedRegex\(")
EXCLUDED_DIRS = {"bin", "obj", ".vs", ".git"}

# Candidate shapes for the dry run: a Regex built from a literal, or a static Regex
# call taking one. Deliberately loose -- it is a hint, not the analyzer's verdict.
CANDIDATE = re.compile(
    r"""(?:
        new\s+Regex\s*\(\s*[@$]*" |
        =\s*new\s*\(\s*[@$]*" |
        \bRegex\s*\.\s*(?:IsMatch|Match|Matches|Replace|Split|Count)\s*\(
    )""",
    re.VERBOSE,
)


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


def source_files(root):
    return [
        p for p in root.rglob("*.cs")
        if not EXCLUDED_DIRS & {part.lower() for part in p.relative_to(root).parts[:-1]}
    ]


def snapshot(files):
    """{path: (sha1, [GeneratedRegex] count)} -- the fingerprint a pass is judged by."""
    state = {}
    for p in files:
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        state[p] = (hashlib.sha1(raw).hexdigest(),
                    len(GENERATED_ATTR.findall(raw.decode("utf-8", "replace"))))
    return state


def blank_literals(text):
    """Same text with literal CONTENT blanked, quotes kept. A `new Regex(` written
    inside a string is not a call site, while a real one keeps its opening quote so
    the candidate pattern still matches."""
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


def candidates(files, solution):
    """[(label, line number, source line)] for the dry run."""
    out = []
    for p in files:
        try:
            text = p.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        if "Regex" not in text:
            continue
        for i, line in enumerate(text.split("\n"), 1):
            if "GeneratedRegex" in line:
                continue
            masked = blank_literals(line)
            if CANDIDATE.search(masked) and '"' in masked:
                out.append((label_for(p, solution), i, line.strip()))
    return out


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
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to fix")
    ap.add_argument("--max-rounds", type=int, default=10,
                    help="cap on fixer passes (default 10; one site per file per pass)")
    ap.add_argument("--allow-dirty", action="store_true",
                    help="run even with uncommitted changes (their diff will be mixed in)")
    ap.add_argument("--dry-run", action="store_true",
                    help="list candidate sites and exit; never invokes dotnet format")
    args = ap.parse_args()

    solution = Path(args.solution).resolve()
    if not solution.exists():
        print(f"error: no such solution: {solution}", file=sys.stderr)
        return 1
    root = solution.parent
    files = source_files(root)

    if args.dry_run:
        found = candidates(files, solution)
        for label, line_no, source in found:
            print(f"  CANDIDATE {label}:{line_no}  {source[:100]}")
        by_file = {}
        for label, _l, _s in found:
            by_file[label] = by_file.get(label, 0) + 1
        print(f"\n{len(found)} candidate site(s) in {len(by_file)} file(s); "
              f"{max(by_file.values(), default=0)} rounds needed for the worst file.")
        print("HEURISTIC, not the analyzer: this rule cannot be enumerated without letting the")
        print("fixer run -- `dotnet build` never reports it and --verify-no-changes reports")
        print("nothing. Expect the real run's count to differ.")
        return 0

    before_git, reason = git_dirty(root)
    if before_git is None:
        print(f"Clean-tree guard skipped: {reason}.")
        before_git = set()
    elif before_git and not args.allow_dirty:
        print(f"REFUSING to run: {len(before_git)} uncommitted change(s) under {root}.",
              file=sys.stderr)
        print("`dotnet format` writes with no output at all, so its edits cannot be told apart\n"
              "from yours afterwards. Commit or stash first, or pass --allow-dirty.",
              file=sys.stderr)
        return 1

    cmd = ["dotnet", "format", "analyzers", str(solution), "--diagnostics", "SYSLIB1045",
           "--severity", "info", "--no-restore"]

    state = snapshot(files)
    start_total = sum(n for _h, n in state.values())
    rounds = 0
    for rounds in range(1, args.max_rounds + 1):
        code, output = run(cmd, cwd=str(root))
        if code != 0:
            print(f"FAILED dotnet format (exit {code}) on round {rounds}:", file=sys.stderr)
            print(output[-4000:], file=sys.stderr)
            return 1
        if "Unable to fix SYSLIB1045" in output:
            print("The CLI reports no code fix for SYSLIB1045 in this SDK. Nothing written.",
                  file=sys.stderr)
            return 1

        files = source_files(root)          # the fixer can add files in principle
        new_state = snapshot(files)
        converted = (sum(n for _h, n in new_state.values())
                     - sum(n for _h, n in state.values()))
        changed_files = [p for p, (h, _n) in new_state.items()
                         if p not in state or state[p][0] != h]
        print(f"  round {rounds}: {len(changed_files)} file(s) changed, "
              f"+{max(0, converted)} [GeneratedRegex] member(s)")
        if not changed_files:
            break
        state = new_state
    else:
        print(f"Stopped at --max-rounds {args.max_rounds}; sites may remain. Re-run to continue.")

    final = snapshot(source_files(root))
    total = sum(n for _h, n in final.values()) - start_total
    if not total:
        print("No SYSLIB1045 conversions were made "
              "(nothing to convert, or the fixer declined every site).")
        return 0

    after_git, reason = git_dirty(root)
    if after_git is not None:
        touched = sorted(after_git - before_git)
        print(f"\nCollateral check: {len(touched)} file(s) changed.")
        carrying = {label_for(p, solution) for p, (_h, n) in final.items() if n}
        extra = [t for t in touched
                 if t.replace("\\", "/") not in carrying and t.endswith(".cs")]
        for rel in extra[:20]:
            print(f"  UNEXPECTED {rel} -- no [GeneratedRegex] in it; review or "
                  f"`git -C {root} checkout -- {rel}`")

    print("\nRebuilding to check nothing broke ...")
    code, output = build(str(solution))
    errors = sorted({(m.group("loc"), m.group("msg").strip()) for m in ERROR.finditer(output)})
    if errors:
        print(f"FAILED dotnet build ({len(errors)} error(s)) -- fix these, then re-run:")
        for loc, msg in errors[:40]:
            print(f"  {loc}: {msg}")
        if len(errors) > 40:
            print(f"  ... and {len(errors) - 40} more")
        print("\nCS0260 means a type could not be made partial where it needed to be;")
        print("CS8795 means a generated partial method lost its implementation.")
        return 1

    print(f"PASSED dotnet build -- added {total} [GeneratedRegex] member(s) in {rounds} round(s).")
    print("\nTWO FOLLOW-UPS FOR A PERSON:")
    print("  * the generated methods are named MyRegex, MyRegex1, MyRegex2 ... -- rename them")
    print("    after what they match; it is a safe, local rename")
    print("  * RegexOptions.Compiled was carried into the attribute verbatim; it described how")
    print("    to build the regex at run time, and the implementation is now generated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
