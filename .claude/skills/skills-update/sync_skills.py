"""Copy skills and shared scripts from a source plugin into a destination plugin, de-branded.

Dry-run by default: reports what would change and writes nothing. `--apply` writes.

Every copied text file passes through the rules in `build_scrub_rules`, in order. After
scrubbing, any remaining brand token is reported as RESIDUE and the run exits 1 without
writing, even with `--apply`, so a new token in the source cannot reach the destination.
Add a rule to clear it.

Output, one line per item:

    ADDED <path>        in the source, not yet in the destination
    CHANGED <path>      differs from the destination after scrubbing
    REMOVED <path>      in the destination, gone from the source
    UNCHANGED <count>   files already identical
    RESIDUE <path>:<line> <token>
    MODE dry-run|apply

Exit codes: 0 clean, 1 residue found, 2 bad arguments.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

NAMESPACE = "DiracSpace"
NAMESPACE_SLUG = NAMESPACE.lower()

IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".ruff_cache", ".venv"}
IGNORED_SUFFIXES = {".pyc"}

Rule = tuple[re.Pattern[str], str]

RESIDUE_PATTERN = re.compile(r"edgraph|edwire|(?<![A-Za-z])eg[-_.]", re.IGNORECASE)


def build_scrub_rules(plugin: str) -> list[Rule]:
    """Ordered rewrite rules. A specific token precedes the general one it would otherwise match."""
    rules: list[tuple[str, str]] = [
        (r"\{name\.replace\('EG\.', 'EdGraph\.'\)\}", "{name}"),
        (r"/edgraph:", f"/{plugin}:"),
        (r"EdGraphAnalysisLevel", "CodeAnalysisLevel"),
        (r"EdGraph\.(?=CodeAnalysis)", ""),
        (r"EdGraph(?=[A-Z])", ""),
        (r"edgraph-code-analysis", "code-analysis"),
        (r"EdGraph team analysis baseline", "Team analysis baseline"),
        (r"\(c\) EdGraph", f"(c) {NAMESPACE}"),
        (r"\b(?:EdGraph|EG)\.Services", f"{NAMESPACE}.Services"),
        (r"eg-platform-saas", f"{NAMESPACE_SLUG}-platform"),
        (r"backend-eg-services-", "backend-services-"),
        (r"(?<![\w-])python (?=\")", "uv run --no-project "),
        (r"(?m)^(\s*)python (?=\S+\.py)", r"\1uv run --no-project "),
        (r"Bash\(python ", "Bash(uv run --no-project "),
    ]
    return [(re.compile(pattern), replacement) for pattern, replacement in rules]


@dataclass
class Report:
    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unchanged: int = 0
    residue: list[str] = field(default_factory=list)
    writes: dict[Path, bytes] = field(default_factory=dict)
    deletes: list[Path] = field(default_factory=list)


def scrub(text: str, rules: list[Rule]) -> str:
    for pattern, replacement in rules:
        text = pattern.sub(replacement, text)
    return text


def find_residue(text: str) -> list[tuple[int, str]]:
    return [
        (number, match.group(0))
        for number, line in enumerate(text.splitlines(), start=1)
        for match in RESIDUE_PATTERN.finditer(line)
    ]


def list_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        path.relative_to(root)
        for path in root.rglob("*")
        if path.is_file()
        and not IGNORED_DIRS.intersection(path.relative_to(root).parts)
        and path.suffix not in IGNORED_SUFFIXES
    )


def plugin_name(plugin_root: Path) -> str:
    manifest = plugin_root / ".claude-plugin" / "plugin.json"
    return json.loads(manifest.read_text(encoding="utf-8"))["name"]


def is_plain_name(name: str) -> bool:
    return name not in {"", ".", ".."} and Path(name).name == name


def plan_file(source: Path, target: Path, shown: str, rules: list[Rule], report: Report) -> None:
    raw = source.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        content = raw
    else:
        scrubbed = scrub(text, rules)
        report.residue.extend(f"{shown}:{number} {token}" for number, token in find_residue(scrubbed))
        content = scrubbed.encode("utf-8")

    if not target.exists():
        report.added.append(shown)
    elif target.read_bytes() != content:
        report.changed.append(shown)
    else:
        report.unchanged += 1
        return
    report.writes[target] = content


def plan_directory(source: Path, dest: Path, label: str, rules: list[Rule], report: Report) -> None:
    source_files = list_files(source)
    for relative in source_files:
        plan_file(source / relative, dest / relative, f"{label}/{relative.as_posix()}", rules, report)

    kept = set(source_files)
    for relative in list_files(dest):
        if relative not in kept:
            report.removed.append(f"{label}/{relative.as_posix()}")
            report.deletes.append(dest / relative)


def run(args: argparse.Namespace) -> int:
    source_root: Path = args.source
    dest_root: Path = args.dest
    for root in (source_root, dest_root):
        if not (root / ".claude-plugin" / "plugin.json").is_file():
            print(f"error: {root} is not a plugin root (no .claude-plugin/plugin.json)", file=sys.stderr)
            return 2

    requested_skills: list[str] = args.skill or []
    requested_scripts: list[str] = args.script or []
    invalid = [name for name in (*requested_skills, *requested_scripts) if not is_plain_name(name)]
    if invalid:
        print(f"error: not a plain name: {', '.join(invalid)}", file=sys.stderr)
        return 2

    missing = [name for name in requested_skills if not (source_root / "skills" / name).is_dir()]
    missing += [name for name in requested_scripts if not (source_root / "scripts" / name).is_file()]
    if missing:
        print(f"error: not in the source: {', '.join(missing)}", file=sys.stderr)
        return 2

    # By default a skill or script that exists only in the destination was removed upstream: plan its removal.
    skills = requested_skills or [path.name for path in sorted((dest_root / "skills").glob("*")) if path.is_dir()]
    scripts = requested_scripts or [path.name for path in sorted((dest_root / "scripts").glob("*")) if path.is_file()]

    rules = build_scrub_rules(plugin_name(dest_root))
    report = Report()
    for name in skills:
        plan_directory(source_root / "skills" / name, dest_root / "skills" / name, f"skills/{name}", rules, report)
    for name in scripts:
        source_file = source_root / "scripts" / name
        if source_file.is_file():
            plan_file(source_file, dest_root / "scripts" / name, f"scripts/{name}", rules, report)
        else:
            report.removed.append(f"scripts/{name}")
            report.deletes.append(dest_root / "scripts" / name)

    for line in report.added:
        print(f"ADDED {line}")
    for line in report.changed:
        print(f"CHANGED {line}")
    for line in report.removed:
        print(f"REMOVED {line}")
    print(f"UNCHANGED {report.unchanged}")
    for line in report.residue:
        print(f"RESIDUE {line}")
    print(f"MODE {'apply' if args.apply else 'dry-run'}")

    if report.residue:
        if args.apply:
            print("error: residue found; nothing was written", file=sys.stderr)
        return 1
    if args.apply:
        for target, content in report.writes.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        for target in report.deletes:
            target.unlink()
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--source", type=Path, required=True, help="source plugin root")
    parser.add_argument("--dest", type=Path, required=True, help="destination plugin root")
    parser.add_argument(
        "--skill", action="append", help="skill to sync, repeatable; default: every skill in the destination"
    )
    parser.add_argument(
        "--script", action="append", help="shared script to sync, repeatable; default: every script in the destination"
    )
    parser.add_argument("--apply", action="store_true", help="write the changes")
    return parser.parse_args(argv)


def main() -> int:
    return run(parse_args())


if __name__ == "__main__":
    sys.exit(main())
