#!/usr/bin/env python3
"""Turn visible instance fields into auto-properties (CA1051).

CA1051 ("do not declare visible instance fields") fires on `public` and
`protected` instance fields. The fix is an auto-property, which is a same-line
edit even when an object initializer runs on for another twenty lines:

    public int Count;                       ->  public int Count { get; set; }
    public readonly JsonSerializerOptions O  ->  public JsonSerializerOptions O { get; }
        = new() { ... };                            = new() { ... };

A `readonly` field becomes a get-only property -- still assignable from the
constructor, still not assignable from anywhere else -- so the accessor set is
chosen from the field, never guessed.

There is no code fixer: `dotnet format analyzers --diagnostics CA1051` prints
"Unable to fix CA1051. No associated code fix found." (verified, SDK 10.0.400) and
Roslyn ships no provider, so the IDE has no quick-fix either. Hence a script.

READ THIS BEFORE RUNNING IT ON ANYTHING SERIALIZED. `System.Text.Json` ignores
public FIELDS by default and serializes public PROPERTIES. Converting a field on a
type that gets serialized therefore ADDS a member to the wire format -- silently,
with a green build and passing unit tests. The same asymmetry bites configuration
binding and any reflection that enumerates one but not the other. The dry run
prints the declaring type for every site so those can be spotted; on a DTO, an
event contract or a settings class, suppress the rule instead of converting.

Also worth knowing: this is a binary-breaking change for anything outside the
solution that reads the member, and `ref`/`out`/`Interlocked` uses of the field
stop compiling (CS0206). The build afterwards catches the last of those; the first
is invisible here, which is why `--include-protected` is opt-in.

SKIPPED AND REPORTED, never guessed at:
  * any attribute on the declaration or the line above -- `[NonSerialized]` and
    friends do not transfer to a property, and several change meaning
  * `volatile` fields, which have no property equivalent
  * fields of a `struct`, where layout and interop can depend on the field
  * multiple declarators on one line, and declarations whose type is not on the
    identifier's line

Usage:
    uv run --no-project fix-ca1051.py --solution src/Foo.slnx [--include-protected] [--skip-tests] [--dry-run]
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

DIAG = re.compile(
    r"^\s*(?P<file>[A-Za-z]:[^(]+\.cs)\((?P<line>\d+),(?P<col>\d+)\): "
    r"warning CA1051:",
    re.MULTILINE,
)
ERROR = re.compile(r"^\s*(?P<loc>[A-Za-z]:[^(]+\(\d+,\d+\)): (?P<msg>error \w+:[^\[]*)", re.MULTILINE)

MODIFIERS = r"(?:public|protected|internal|static|readonly|volatile|new|unsafe|required)"
DECL_LEAD = re.compile(r"^(?P<indent>\s*)(?P<mods>(?:" + MODIFIERS + r"\s+)*)")
TYPE_DECL = re.compile(r"\b(?P<kind>class|struct|record|interface)\b")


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


def code_part(line):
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


def has_top_level_comma(text):
    depth = 0
    for ch in text:
        if ch in "<([{":
            depth += 1
        elif ch in ">)]}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            return True
    return False


def label_for(path, solution):
    try:
        return path.relative_to(solution.parent).as_posix()
    except ValueError:
        return str(path)


REFERENCE_GLOBS = ("*.cs", "*.json", "*.yml", "*.yaml", "*.config", "*.xml")


def find_outside_references(search_root, declaring_file, name):
    """-> (files, reflective) for uses of `name` outside its declaring file.

    The rebuild only catches compile-time breaks inside the solution. Another
    solution in the repo, a mapper or a string-keyed lookup (`"name"` in reflection,
    serializer or config) would not fail until run time, so look at the whole tree.
    `reflective` counts the hits where the name sits inside a string literal."""
    files, reflective = set(), 0
    word = re.compile(rf"\b{re.escape(name)}\b")
    quoted = re.compile(rf"[\"']{re.escape(name)}[\"']")
    skip = {"obj", "bin", "node_modules", ".git"}
    for pattern in REFERENCE_GLOBS:
        for p in search_root.rglob(pattern):
            if skip.intersection(p.parts) or p.resolve() == declaring_file:
                continue
            try:
                text = p.read_text(encoding="utf-8-sig", errors="ignore")
            except OSError:
                continue
            if word.search(text):
                files.add(p)
                reflective += len(quoted.findall(text))
    return sorted(files), reflective


def repo_root(start):
    code, out = run(["git", "-C", str(start), "rev-parse", "--show-toplevel"])
    return Path(out.strip()) if code == 0 and out.strip() else start


def parse_diagnostics(output):
    sites = {}
    for m in DIAG.finditer(output):
        sites.setdefault(Path(m.group("file")).resolve(), set()).add(
            (int(m.group("line")), int(m.group("col")))
        )
    return {f: sorted(s, reverse=True) for f, s in sites.items()}


def enclosing_type(lines, decl_index):
    """-> (kind, name) of the nearest type declaration above, or (None, None)."""
    for i in range(decl_index, -1, -1):
        m = TYPE_DECL.search(code_part(lines[i]))
        if m:
            after = code_part(lines[i])[m.end():].strip()
            name = re.match(r"[A-Za-z_]\w*", after)
            return m.group("kind"), (name.group(0) if name else "?")
    return None, None


def plan_property(line, col, name):
    """-> (new_line, accessors, type_text) or (None, reason, None)."""
    prefix = line[: col - 1]
    if "[" in prefix:
        return None, "attribute on the declaration line", None
    m = DECL_LEAD.match(prefix)
    if not m:
        return None, "could not parse modifiers", None
    mods = m.group("mods").split()
    if "volatile" in mods:
        return None, "volatile field has no property equivalent", None
    if "static" in mods:
        return None, "static field -- CA1051 targets instance fields; left alone", None

    if name.startswith("_"):
        return None, ("underscore-prefixed name -- written as a private field; a public "
                      "property would expose it, so make it private instead"), None

    type_text = prefix[m.end():].strip()
    if not type_text:
        return None, "type is not on the identifier's line", None
    # `public int A, B;` reports A and B separately: for B the prefix is `int A,`,
    # so the comma has to be looked for on both sides of the identifier.
    if has_top_level_comma(type_text):
        return None, "multiple declarators on one line", None

    rest = line[col - 1 + len(name):]
    stripped = rest.strip()
    if has_top_level_comma(stripped.split("=")[0]):
        return None, "multiple declarators on one line", None

    accessors = "{ get; }" if "readonly" in mods else "{ get; set; }"
    keep = [x for x in mods if x != "readonly"]
    head = f"{m.group('indent')}{' '.join(keep)} {type_text} {name} {accessors}"

    if stripped.startswith(";"):
        return head + stripped[1:], accessors, type_text   # a property takes no `;`
    if stripped.startswith("="):
        return f"{head} {stripped}", accessors, type_text  # initializer continues as-is
    return None, f"unexpected text after the field name: {stripped[:40]!r}", None


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--solution", required=True, help="path to the .sln/.slnx to build and scan")
    ap.add_argument("--include-protected", action="store_true",
                    help="also convert protected fields (breaking for external subclasses)")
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
        print("No CA1051 diagnostics.")
        return 0

    is_test = re.compile(r"Tests?\b")
    search_root = repo_root(solution.parent)
    report, skipped = [], []
    total = filtered = 0

    for path, entries in sorted(diagnostics.items()):
        if args.skip_tests and is_test.search(str(path)):
            filtered += len(entries)
            continue

        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        lines = raw.decode("utf-8-sig").split("\n")
        label = label_for(path, solution)
        changed = False

        for line_no, col in entries:  # bottom-up
            raw_line = lines[line_no - 1]
            line = raw_line.rstrip("\r")
            carriage = raw_line[len(line):]

            named = re.match(r"[A-Za-z_]\w*", line[col - 1:])
            if not named:
                skipped.append((label, line_no, "no identifier at the reported column"))
                continue
            name = named.group(0)

            above = code_part(lines[line_no - 2]).strip() if line_no >= 2 else ""
            if above.startswith("[") and above.endswith("]"):
                skipped.append((label, line_no, f"{name}: attribute on the line above"))
                continue

            kind, type_name = enclosing_type(lines, line_no - 1)
            if kind == "struct":
                skipped.append((label, line_no,
                                f"{name}: field of struct {type_name} -- layout/interop risk"))
                continue
            if not args.include_protected and re.search(r"\bprotected\b", line[: col - 1]):
                skipped.append((label, line_no, (
                    f"{name}: protected -- breaking for external subclasses; "
                    "pass --include-protected")))
                continue

            new_line, info, type_text = plan_property(line, col, name)
            if new_line is None:
                skipped.append((label, line_no, f"{name}: {info}"))
                continue

            lines[line_no - 1] = new_line + carriage
            report.append((label, line_no, type_name or "?", type_text, name, info,
                           find_outside_references(search_root, path, name)))
            total += 1
            changed = True

        if changed and not args.dry_run:
            path.write_bytes(
                (b"\xef\xbb\xbf" if bom else b"") + "\n".join(lines).encode("utf-8")
            )

    verb = "WOULD CONVERT" if args.dry_run else "CONVERTED"
    for label, line_no, owner, type_text, name, accessors, refs in sorted(
            report, key=lambda r: r[:6]):
        print(f"  {verb} {label}:{line_no}  {owner}.{name}: "
              f"{type_text} field -> property {accessors}")
        files, reflective = refs
        if files:
            shown = ", ".join(label_for(f, search_root / "x") for f in files[:3])
            more = f" (+{len(files) - 3} more)" if len(files) > 3 else ""
            note = (f"; {reflective} inside a string literal -- reflection or binding risk"
                    if reflective else "")
            print(f"      REFERENCED OUTSIDE its file: {len(files)} file(s){note}: {shown}{more}")
    for label, line_no, reason in sorted(skipped):
        print(f"  SKIP {label}:{line_no} -- {reason}")

    verb = "Would convert" if args.dry_run else "Converted"
    print(f"\n{verb} {total} field(s)   Skipped: {len(skipped)}")
    if filtered:
        print(f"Test projects were excluded by --skip-tests ({filtered} site(s)).")
    if total:
        print("\nCHECK THE DECLARING TYPES ABOVE. System.Text.Json serializes public properties")
        print("but ignores public fields, so converting a member of a serialized type adds it to")
        print("the wire format with nothing failing to tell you.")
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
        print("\nCS0206 means the field was passed by ref/out somewhere; a property cannot be,")
        print("so that call site needs a local, or that field should stay a field.")
        return 1
    print("PASSED dotnet build -- no errors introduced.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
