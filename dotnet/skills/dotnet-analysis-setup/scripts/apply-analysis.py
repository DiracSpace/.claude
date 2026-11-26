"""Applies one analysis level's config artifacts to one .NET service.

Writes the tool-owned CodeAnalysis.props, a managed import block in
Directory.Build.props, and a managed region in .editorconfig — all at the service's config
root (the solution's directory). Foreign content in the two shared files is preserved
byte-for-byte. Re-running at the applied level is a no-op; switching level replaces only
managed content.

Exit codes: 0 = applied or no-op; 1 = hard failure (bad --root, no solution/csproj, a
hand-edited CodeAnalysis.props without --force, or an unwritable file).
"""

import sys
from argparse import ArgumentParser
from dataclasses import dataclass
from pathlib import Path

from _analysis_common import (
    DIRECTORY_BUILD_PROPS_NAME,
    EDITORCONFIG_NAME,
    LEVEL_NAMES,
    PROPS_FILE_NAME,
    TEAM_BASELINE_NAME,
    AnalysisSetupError,
    detect_newline,
    directory_build_props_has_foreign_content,
    editorconfig_foreign_line_count,
    find_csproj_files,
    load_team_baseline_lines,
    parse_props_level,
    props_is_hand_edited,
    read_text_preserving_bom,
    render_codeanalysis_props,
    resolve_config_root,
    team_baseline_rules,
    upsert_directory_build_props_text,
    upsert_editorconfig_text,
    write_text_preserving_bom,
)


@dataclass
class PlannedFile:
    """One config artifact's desired state and how it differs from disk."""

    path: Path
    new_text: str
    had_bom: bool
    action: str  # "WROTE" (new) | "UPDATED" (existing changed) | "UNCHANGED"
    preserved_note: str | None = None


@dataclass
class ApplyPlan:
    """Everything apply needs to report and execute for one run."""

    config_root: Path
    level: str
    previous_level: str | None
    files: list[PlannedFile]
    warnings: list[str]
    team_rules: list[tuple[str, str]]


def build_plan(root: Path, level: str, *, force: bool) -> ApplyPlan:
    """Compute the desired state of the three artifacts without writing anything."""
    config_root = resolve_config_root(root)
    if not find_csproj_files(config_root):
        raise AnalysisSetupError(f"no .csproj files found under {config_root}")

    warnings: list[str] = []
    files: list[PlannedFile] = []

    # Load once and thread it through: a mid-run edit to the template must not make the
    # planned .editorconfig disagree with the one written to disk.
    baseline_lines = load_team_baseline_lines()

    props_path = config_root / PROPS_FILE_NAME
    previous_level: str | None = None
    props_newline = "\r\n"
    if props_path.exists():
        props_text, props_bom = read_text_preserving_bom(props_path)
        props_newline = detect_newline(props_text)
        if props_is_hand_edited(props_text):
            if not force:
                raise AnalysisSetupError(
                    f"{PROPS_FILE_NAME} at {config_root} was hand-edited (marker missing or "
                    "content drifted from its canonical render); re-run with --force to "
                    "overwrite, or move the hand edit into the service's own .editorconfig "
                    "content below the managed region"
                )
            warnings.append(
                f"hand_edited_props: overwriting hand-edited {PROPS_FILE_NAME} because --force was passed"
            )
        else:
            previous_level = parse_props_level(props_text)
    else:
        props_text, props_bom = None, False

    desired_props = render_codeanalysis_props(level, newline=props_newline)
    files.append(
        PlannedFile(
            path=props_path,
            new_text=desired_props,
            had_bom=props_bom,
            action=classify(props_text, desired_props),
        )
    )

    dbp_path = config_root / DIRECTORY_BUILD_PROPS_NAME
    dbp_text, dbp_bom = read_file_if_exists(dbp_path)
    desired_dbp = upsert_directory_build_props_text(dbp_text)
    dbp_note = None
    if dbp_text is not None and directory_build_props_has_foreign_content(dbp_text):
        dbp_note = f"PRESERVED existing {DIRECTORY_BUILD_PROPS_NAME} content outside managed block"
    files.append(
        PlannedFile(
            path=dbp_path,
            new_text=desired_dbp,
            had_bom=dbp_bom,
            action=classify(dbp_text, desired_dbp),
            preserved_note=dbp_note,
        )
    )

    ec_path = config_root / EDITORCONFIG_NAME
    ec_text, ec_bom = read_file_if_exists(ec_path)
    desired_ec = upsert_editorconfig_text(ec_text, level, baseline_lines=baseline_lines)
    ec_note = None
    if ec_text is not None:
        foreign_lines = editorconfig_foreign_line_count(ec_text)
        if foreign_lines:
            ec_note = (
                f"PRESERVED existing {EDITORCONFIG_NAME} content below managed region "
                f"({foreign_lines} lines)"
            )
    files.append(
        PlannedFile(
            path=ec_path,
            new_text=desired_ec,
            had_bom=ec_bom,
            action=classify(ec_text, desired_ec),
            preserved_note=ec_note,
        )
    )

    return ApplyPlan(
        config_root=config_root,
        level=level,
        previous_level=previous_level,
        files=files,
        warnings=warnings,
        team_rules=team_baseline_rules(baseline_lines),
    )


def read_file_if_exists(path: Path) -> tuple[str | None, bool]:
    """Read a file's text and BOM flag, or (None, False) when it doesn't exist."""
    if not path.exists():
        return None, False
    return read_text_preserving_bom(path)


def classify(current: str | None, desired: str) -> str:
    """Classify one artifact's transition: WROTE (new), UPDATED (changed), or UNCHANGED."""
    if current is None:
        return "WROTE"
    return "UNCHANGED" if current == desired else "UPDATED"


def team_baseline_line(plan: ApplyPlan) -> str:
    """One line naming the team-wide rule opt-outs embedded in the managed region."""
    if not plan.team_rules:
        return f"TEAM BASELINE none ({TEAM_BASELINE_NAME} is empty or missing)"
    rules = ", ".join(
        rule if severity == "none" else f"{rule}={severity}"
        for rule, severity in plan.team_rules
    )
    return f"TEAM BASELINE {len(plan.team_rules)} rule(s) from {TEAM_BASELINE_NAME}: {rules}"


def run(root: Path, level: str, *, dry_run: bool, force: bool) -> int:
    """Plan, report, and (unless dry-run) execute one apply. Returns the exit code."""
    plan = build_plan(root, level, force=force)
    to_write = [file for file in plan.files if file.action != "UNCHANGED"]

    if not to_write:
        print(f"No changes: level '{level}' already applied at {plan.config_root}")
        print(team_baseline_line(plan))
        return 0

    print(f"LEVEL {plan.previous_level or 'none'} -> {level}")
    for file in plan.files:
        print(f"{file.action} {file.path.relative_to(root).as_posix()}")
    for file in plan.files:
        if file.preserved_note:
            print(file.preserved_note)
    print(team_baseline_line(plan))
    for warning in plan.warnings:
        print(f"WARNING: {warning}")

    if not dry_run:
        for file in to_write:
            write_text_preserving_bom(file.path, file.new_text, file.had_bom)

    print("Summary:")
    print(f"  Level: {level}")
    print(f"  Config root: {plan.config_root.relative_to(root).as_posix()}")
    if dry_run:
        print("  DRY RUN - no files were written")
        print("  Files written: 0")
    else:
        print(f"  Files written: {len(to_write)}")
    return 0


def main() -> int:
    """CLI entry point."""
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="the service's root directory")
    parser.add_argument("--level", required=True, choices=LEVEL_NAMES)
    parser.add_argument("--dry-run", action="store_true", help="report without writing")
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite a hand-edited CodeAnalysis.props",
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"error: --root is not a directory: {root}", file=sys.stderr)
        return 1

    try:
        return run(root, args.level, dry_run=args.dry_run, force=args.force)
    except (AnalysisSetupError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
