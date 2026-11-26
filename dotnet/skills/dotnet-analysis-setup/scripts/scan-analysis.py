"""Read-only inventory of one .NET service's code-analysis configuration state.

Prints a single JSON document to stdout describing the config root, every project, the
currently applied analysis level (if any), the state of the three config artifacts,
structural hazards, and warnings about per-project properties that would override the
level baseline. Never writes anything.

Exit codes: 0 = report printed; 1 = bad --root, no solution, or no .csproj files.
"""

import json
import sys
from argparse import ArgumentParser
from pathlib import Path

from _analysis_common import (
    DBP_BLOCK_RE,
    DIRECTORY_BUILD_PROPS_NAME,
    EC_REGION_RE,
    EDITORCONFIG_NAME,
    PROPS_FILE_NAME,
    TEAM_BASELINE_PATH,
    AnalysisSetupError,
    AnalysisWarning,
    CodeAnalysisPropsState,
    DirectoryBuildPropsState,
    EditorconfigState,
    ExistingState,
    Hazard,
    ProjectInfo,
    ScanReport,
    TeamBaselineState,
    directory_build_props_has_foreign_content,
    editorconfig_foreign_line_count,
    extract_analysis_properties,
    extract_target_frameworks,
    find_csproj_files,
    find_solution_files,
    load_team_baseline_lines,
    parse_props_level,
    props_is_hand_edited,
    read_text_preserving_bom,
    resolve_config_root,
    team_baseline_rules,
    upsert_directory_build_props_text,
    upsert_editorconfig_text,
)

FUNCTIONS_MARKERS = ("Microsoft.Azure.Functions.Worker", "<AzureFunctionsVersion")
GRPC_MARKERS = ("<Protobuf ", "Grpc.Tools", "Grpc.AspNetCore", "Google.Protobuf")


def scan_projects(
    config_root: Path, root: Path
) -> tuple[list[ProjectInfo], list[Hazard], list[AnalysisWarning]]:
    """Scan every csproj under the config root for TFMs, overrides, and per-project hazards."""
    projects: list[ProjectInfo] = []
    hazards: list[Hazard] = []
    warnings: list[AnalysisWarning] = []

    for csproj in find_csproj_files(config_root):
        text, _ = read_text_preserving_bom(csproj)
        rel_path = csproj.relative_to(root).as_posix()
        properties = extract_analysis_properties(text)

        projects.append(
            {
                "rel_path": rel_path,
                "target_frameworks": extract_target_frameworks(text),
                "analysis_properties": properties,
            }
        )

        for name, value in sorted(properties.items()):
            warnings.append(
                {
                    "type": "preexisting_csproj_analysis_property",
                    "path": rel_path,
                    "detail": f"{name}={value} in the csproj overrides the level baseline",
                }
            )

        if any(marker in text for marker in FUNCTIONS_MARKERS):
            hazards.append(
                {
                    "type": "azure_functions_worker",
                    "path": rel_path,
                    "detail": (
                        "Azure Functions project: the SDK generates a WorkerExtensions.csproj "
                        "under obj/ that inherits Directory.Build.props; the generated props "
                        "file guards it via MSBuildProjectName, but verify this project builds"
                    ),
                }
            )

        if any(marker in text for marker in GRPC_MARKERS):
            hazards.append(
                {
                    "type": "grpc_codegen",
                    "path": rel_path,
                    "detail": (
                        "gRPC/protobuf codegen: generated sources are auto-generated-tagged and "
                        "exempt from IDE rules, but compiler warnings can still surface there"
                    ),
                }
            )

    return projects, hazards, warnings


def scan_tree_hazards(root: Path, config_root: Path) -> list[Hazard]:
    """Detect hazards that concern the tree shape rather than any single project."""
    hazards: list[Hazard] = []

    if config_root != root:
        covered = find_csproj_files(config_root)
        for csproj in find_csproj_files(root):
            if csproj not in covered:
                hazards.append(
                    {
                        "type": "legacy_tree_outside_config_root",
                        "path": csproj.relative_to(root).as_posix(),
                        "detail": "csproj outside the config root will NOT be covered by the analysis config",
                    }
                )

    for ancestor in config_root.parents:
        candidate = ancestor / EDITORCONFIG_NAME
        if candidate.exists():
            hazards.append(
                {
                    "type": "parent_editorconfig_found",
                    "path": str(candidate),
                    "detail": (
                        "an .editorconfig above the config root exists; the managed region's "
                        "root = true stops inheritance from it"
                    ),
                }
            )
            break

    return hazards


def scan_existing_state(
    config_root: Path, root: Path
) -> tuple[ExistingState, list[Hazard], list[AnalysisWarning]]:
    """Report the state of the three config artifacts at the config root."""
    hazards: list[Hazard] = []
    warnings: list[AnalysisWarning] = []

    dbp_path = config_root / DIRECTORY_BUILD_PROPS_NAME
    dbp_state: DirectoryBuildPropsState = {
        "exists": False,
        "has_managed_block": False,
        "has_foreign_content": False,
    }
    if dbp_path.exists():
        text, _ = read_text_preserving_bom(dbp_path)
        dbp_state = {
            "exists": True,
            "has_managed_block": DBP_BLOCK_RE.search(text) is not None,
            "has_foreign_content": directory_build_props_has_foreign_content(text),
        }

    ec_path = config_root / EDITORCONFIG_NAME
    ec_state: EditorconfigState = {
        "exists": False,
        "has_managed_region": False,
        "foreign_line_count": 0,
    }
    if ec_path.exists():
        text, _ = read_text_preserving_bom(ec_path)
        ec_state = {
            "exists": True,
            "has_managed_region": EC_REGION_RE.search(text) is not None,
            "foreign_line_count": editorconfig_foreign_line_count(text),
        }
        if "resharper_" in text:
            hazards.append(
                {
                    "type": "resharper_editorconfig_keys",
                    "path": ec_path.relative_to(root).as_posix(),
                    "detail": (
                        "existing .editorconfig carries ReSharper-specific keys; the managed "
                        "baseline may fight ReSharper's formatting expectations"
                    ),
                }
            )

    props_path = config_root / PROPS_FILE_NAME
    props_state: CodeAnalysisPropsState = {
        "exists": False,
        "level": None,
        "hand_edited": False,
    }
    if props_path.exists():
        text, _ = read_text_preserving_bom(props_path)
        props_state = {
            "exists": True,
            "level": parse_props_level(text),
            "hand_edited": props_is_hand_edited(text),
        }
        if props_state["hand_edited"]:
            warnings.append(
                {
                    "type": "hand_edited_props",
                    "path": props_path.relative_to(root).as_posix(),
                    "detail": (
                        f"{PROPS_FILE_NAME} does not match its canonical render; apply will "
                        "refuse without --force"
                    ),
                }
            )

    existing: ExistingState = {
        "directory_build_props": dbp_state,
        "editorconfig": ec_state,
        "codeanalysis_props": props_state,
    }
    return existing, hazards, warnings


def scan_team_baseline() -> TeamBaselineState:
    """Report the team-wide opt-outs the skill embeds at every level."""
    lines = load_team_baseline_lines()
    rules = team_baseline_rules(lines)
    return {
        "path": TEAM_BASELINE_PATH.as_posix(),
        "exists": TEAM_BASELINE_PATH.exists(),
        "suppressed_rules": [rule for rule, severity in rules if severity == "none"],
        "other_rules": {
            rule: severity for rule, severity in rules if severity != "none"
        },
    }


def check_already_configured(config_root: Path, level: str | None) -> bool:
    """Return True when all three artifacts are already at the fixed point for level."""
    if level is None:
        return False

    dbp_path = config_root / DIRECTORY_BUILD_PROPS_NAME
    if not dbp_path.exists():
        return False
    dbp_text, _ = read_text_preserving_bom(dbp_path)
    if upsert_directory_build_props_text(dbp_text) != dbp_text:
        return False

    ec_path = config_root / EDITORCONFIG_NAME
    if not ec_path.exists():
        return False
    ec_text, _ = read_text_preserving_bom(ec_path)
    return upsert_editorconfig_text(ec_text, level) == ec_text


def build_report(root: Path) -> ScanReport:
    """Assemble the full scan report for one service root."""
    config_root = resolve_config_root(root)

    projects, project_hazards, project_warnings = scan_projects(config_root, root)
    if not projects:
        raise AnalysisSetupError(f"no .csproj files found under {config_root}")

    existing, state_hazards, state_warnings = scan_existing_state(config_root, root)
    hazards = project_hazards + scan_tree_hazards(root, config_root) + state_hazards

    solutions = [
        path.relative_to(root).as_posix() for path in find_solution_files(root)
    ]
    solution_dirs = {Path(solution).parent for solution in solutions}
    if len(solution_dirs) > 1:
        hazards.append(
            {
                "type": "multiple_solutions",
                "path": ", ".join(sorted(solutions)),
                "detail": "solutions in more than one directory; config root is the shallowest",
            }
        )

    non_net8 = sorted(
        {
            tfm
            for project in projects
            for tfm in project["target_frameworks"]
            if tfm != "net8.0"
        }
    )
    if non_net8:
        hazards.append(
            {
                "type": "mixed_target_frameworks",
                "path": ", ".join(non_net8),
                "detail": "projects target frameworks other than net8.0; AnalysisLevel is pinned to 8.0",
            }
        )

    current_level = existing["codeanalysis_props"]["level"]
    if existing["codeanalysis_props"]["hand_edited"]:
        current_level = None

    return {
        "root": root.as_posix(),
        "config_root": config_root.relative_to(root).as_posix()
        if config_root != root
        else ".",
        "solutions": solutions,
        "current_level": current_level,
        "projects": projects,
        "existing": existing,
        "team_baseline": scan_team_baseline(),
        "hazards": hazards,
        "warnings": project_warnings + state_warnings,
        "idempotency": {
            "already_configured": check_already_configured(config_root, current_level),
            "current_level": current_level,
        },
    }


def main() -> int:
    """CLI entry point."""
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="the service's root directory")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"error: --root is not a directory: {root}", file=sys.stderr)
        return 1

    try:
        report = build_report(root)
    except AnalysisSetupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
