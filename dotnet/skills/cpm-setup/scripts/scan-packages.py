#!/usr/bin/env python3
"""
Read-only scan of .csproj files under a directory for NuGet Central Package
Management (CPM) conversion planning. Never writes files.
"""

import argparse
import json
import sys
from pathlib import Path

from _cpm_common import (
    build_package_report,
    check_already_centrally_managed,
    find_csproj_files,
)


def find_ancestor_directory_packages_props(root: Path) -> Path | None:
    """Walk upward from root looking for a pre-existing Directory.Packages.props that would take precedence."""
    for parent in root.parents:
        candidate = parent / "Directory.Packages.props"
        if candidate.exists():
            return candidate

    return None


def check_idempotency(root: Path) -> dict:
    """Report whether root is already centrally managed, and whether an ancestor CPM file exists."""
    props_path = root / "Directory.Packages.props"
    props_exists = props_path.exists()
    ancestor = find_ancestor_directory_packages_props(root)

    return {
        "directory_packages_props_exists": props_exists,
        "directory_packages_props_path": "Directory.Packages.props" if props_exists else None,
        "already_centrally_managed": check_already_centrally_managed(root),
        "ancestor_directory_packages_props_path": ancestor.as_posix() if ancestor else None,
    }


def describe_existing_directory_build_props(root: Path) -> str | None:
    """Report whether a Directory.Build.props already exists at root."""
    return "Directory.Build.props" if (root / "Directory.Build.props").exists() else None


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Scan .csproj files under a directory and report NuGet Central "
        "Package Management readiness (read-only, writes nothing)."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="Directory to scan recursively for .csproj files (default: current directory)",
    )
    args = parser.parse_args()

    root = args.root.resolve()

    if not root.is_dir():
        print(f"ERROR: --root {root} is not a directory", file=sys.stderr)
        return 1

    csproj_files = find_csproj_files(root)
    if not csproj_files:
        print(f"ERROR: no .csproj files found under {root}", file=sys.stderr)
        return 1

    packages, warnings = build_package_report(csproj_files, root)

    report = {
        "root": root.as_posix(),
        "csproj_count": len(csproj_files),
        "package_count": len(packages),
        "packages": packages,
        "idempotency": check_idempotency(root),
        "warnings": warnings,
        "existing_directory_build_props": describe_existing_directory_build_props(root),
    }

    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
