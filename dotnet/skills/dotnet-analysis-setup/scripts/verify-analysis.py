"""Builds one .NET service and reports its analysis diagnostics grouped by rule ID.

Runs `dotnet restore` then `dotnet build --no-restore` against the service's solution and
aggregates every compiler/analyzer diagnostic (CA/IDE/CS/NU/SYSLIB) into `DIAG` lines
sorted by count. At the recommended/strict levels a nonzero diagnostic count is the
expected outcome, not a failure of the tooling.

Exit codes: 0 = build succeeded (warnings allowed); 1 = build/restore failed, the dotnet
CLI is missing, or the service root is invalid.
"""

import re
import subprocess
import sys
from argparse import ArgumentParser
from pathlib import Path
from shutil import which
from typing import TypedDict

from _analysis_common import (
    AnalysisSetupError,
    find_solution_files,
    resolve_config_root,
)

DIAGNOSTIC_RE = re.compile(
    r"^(?P<location>.+?)(?:\((?P<position>\d+,\d+)\))?\s*:\s+"
    r"(?P<severity>warning|error)\s+"
    r"(?P<id>(?:CA|IDE|CS|NU|SYSLIB)\d+)\s*:",
    re.IGNORECASE,
)


class DiagnosticGroup(TypedDict):
    """One rule ID's aggregated occurrences across the build output."""

    id: str
    severity: str
    count: int
    example_location: str


def parse_build_diagnostics(output: str) -> list[DiagnosticGroup]:
    """Aggregate MSBuild output into per-rule diagnostic groups, deduplicated.

    MSBuild repeats the same diagnostic once per project that (transitively) compiles the
    file, so occurrences are deduplicated on (location, position, id) before counting.
    """
    seen: set[tuple[str, str, str]] = set()
    by_id: dict[str, DiagnosticGroup] = {}

    for line in output.splitlines():
        match = DIAGNOSTIC_RE.match(line.strip())
        if not match:
            continue

        location = match.group("location").strip()
        position = match.group("position") or ""
        rule_id = match.group("id").upper()
        severity = match.group("severity").lower()

        key = (location, position, rule_id)
        if key in seen:
            continue
        seen.add(key)

        example = f"{location}({position})" if position else location
        group = by_id.get(rule_id)
        if group is None:
            by_id[rule_id] = {
                "id": rule_id,
                "severity": severity,
                "count": 1,
                "example_location": example,
            }
        else:
            group["count"] += 1
            if severity == "error":
                group["severity"] = "error"

    return sorted(by_id.values(), key=lambda group: (-group["count"], group["id"]))


def format_diagnostic_summary(groups: list[DiagnosticGroup], top: int) -> list[str]:
    """Render the DIAG lines (top N) plus the totals line."""
    lines = [
        f"DIAG {group['id']} {group['severity']} {group['count']} {group['example_location']}"
        for group in groups[:top]
    ]
    if len(groups) > top:
        lines.append(f"... {len(groups) - top} more rule(s) beyond --summary-top {top}")
    total = sum(group["count"] for group in groups)
    lines.append(f"Distinct rules: {len(groups)}, total diagnostics: {total}")
    return lines


def pick_solution(root: Path) -> Path:
    """Pick the solution to build: the one in the config root (alphabetically first)."""
    config_root = resolve_config_root(root)
    solutions = [
        path for path in find_solution_files(root) if path.parent == config_root
    ]
    return solutions[0]


def run_dotnet(arguments: list[str], cwd: Path) -> tuple[int, str]:
    """Run a dotnet command, returning (exit code, combined output)."""
    completed = subprocess.run(
        ["dotnet", *arguments],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def main() -> int:
    """CLI entry point."""
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="the service's root directory")
    parser.add_argument(
        "--summary-top",
        type=int,
        default=20,
        help="max DIAG lines to print (default 20)",
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"error: --root is not a directory: {root}", file=sys.stderr)
        return 1

    if which("dotnet") is None:
        print("FAILED dotnet build verification: dotnet CLI not found on PATH")
        return 1

    try:
        solution = pick_solution(root)
    except AnalysisSetupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(f"Building {solution.relative_to(root).as_posix()}")

    restore_code, restore_output = run_dotnet(["restore", str(solution)], cwd=root)
    if restore_code != 0:
        print("FAILED dotnet restore")
        print(restore_output[-4000:])
        return 1

    build_code, build_output = run_dotnet(
        ["build", str(solution), "--no-restore"], cwd=root
    )
    groups = parse_build_diagnostics(build_output)
    error_count = sum(
        group["count"] for group in groups if group["severity"] == "error"
    )

    if build_code == 0:
        print("PASSED dotnet build")
    else:
        print(f"FAILED dotnet build ({error_count} errors)")

    for line in format_diagnostic_summary(groups, args.summary_top):
        print(line)

    return 0 if build_code == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
