#!/usr/bin/env python3
"""
Converts one service's .csproj files to NuGet Central Package Management (CPM):
writes Directory.Packages.props (+ Directory.Build.props with NU1507 suppressed),
and strips Version attributes from every PackageReference under --root.
"""

import argparse
import re
import sys
from pathlib import Path

from _cpm_common import (
    BROAD_PACKAGE_REF_TAG,
    STRICT_PACKAGE_REF,
    PackageEntry,
    ReferenceWarning,
    build_package_report,
    check_already_centrally_managed,
    find_comment_spans,
    find_csproj_files,
    find_dockerfiles,
    is_within_any_span,
    read_text_preserving_bom,
    write_bytes_atomic,
    write_text_preserving_bom,
)

PROPERTY_GROUP_OPEN = re.compile(r"<PropertyGroup\b[^>]*>")

DIRECTORY_BUILD_PROPS_TEMPLATE = """<Project>
  <PropertyGroup>
    <!-- Ignore NuGet multiple sources warning -->
    <NoWarn>$(NoWarn);NU1507</NoWarn>
  </PropertyGroup>
</Project>
"""

# Every Dockerfile in this repo's build stage anchors on a literal `WORKDIR /src` line before
# its first COPY of a project folder/csproj (or, for the restore-then-copy-everything shape, its
# `dotnet restore` step) — inserting right after that line covers both shapes.
WORKDIR_SRC_LINE = re.compile(r"(?m)^WORKDIR /src[ \t]*\r?\n")
DOCKERFILE_PROPS_COPY = 'COPY ["Directory.Packages.props", "."]\nCOPY ["Directory.Build.props", "."]\n'


def build_directory_packages_props(packages: list[PackageEntry]) -> str:
    """Render the Directory.Packages.props XML content for the given resolved packages."""
    sorted_packages = sorted(packages, key=lambda package: package["id"].lower())
    lines = [
        "<Project>",
        "  <PropertyGroup>",
        "    <ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally>",
        "  </PropertyGroup>",
        "  <ItemGroup>",
    ]
    lines += [
        f'    <PackageVersion Include="{package["id"]}" Version="{package["resolved_version"]}" />'
        for package in sorted_packages
    ]
    lines += ["  </ItemGroup>", "</Project>", ""]
    return "\n".join(lines)


def patch_directory_build_props(text: str) -> tuple[str, bool]:
    """Insert NU1507 suppression into an existing Directory.Build.props if not already present."""
    if "NU1507" in text:
        return text, False

    # Only splice into an unconditional PropertyGroup — inserting into one guarded by a
    # Condition attribute would make the suppression apply only under that condition.
    unconditional_open = next(
        (match for match in PROPERTY_GROUP_OPEN.finditer(text) if "Condition=" not in match.group(0)),
        None,
    )

    if unconditional_open:
        close_match = re.search(r"</PropertyGroup>", text[unconditional_open.end() :])
        if close_match:
            insert_at = unconditional_open.end() + close_match.start()
            insertion = "    <!-- Ignore NuGet multiple sources warning -->\n    <NoWarn>$(NoWarn);NU1507</NoWarn>\n  "
            return text[:insert_at] + insertion + text[insert_at:], True

    project_open = re.search(r"<Project[^>]*>", text)
    if not project_open:
        return text, False

    new_property_group = (
        "\n  <PropertyGroup>\n"
        "    <!-- Ignore NuGet multiple sources warning -->\n"
        "    <NoWarn>$(NoWarn);NU1507</NoWarn>\n"
        "  </PropertyGroup>"
    )
    return text[: project_open.end()] + new_property_group + text[project_open.end() :], True


def strip_versions(text: str) -> tuple[str, int]:
    """Remove the Version attribute from every strict PackageReference tag. Returns (new_text, count).

    Operates tag-by-tag using the same BROAD_PACKAGE_REF_TAG/STRICT_PACKAGE_REF classification as
    _cpm_common.classify_package_references, so a tag carrying VersionOverride= (or any other form
    that classify_package_references routes to warnings instead of occurrences) is left untouched
    here too — the two must never disagree on which lines get mutated. A tag inside an XML comment
    (a deliberately disabled PackageReference) is left byte-for-byte untouched too — it's dead code,
    not a real reference, and must never be centralized or have its Version rewritten.
    """
    count = 0
    comment_spans = find_comment_spans(text)

    def _strip_tag(match: re.Match[str]) -> str:
        nonlocal count
        tag = match.group(0)

        if is_within_any_span(match.start(), comment_spans):
            return tag  # commented-out — dead code, leave it exactly as-is

        if "VersionOverride=" in tag:
            return tag  # left untouched — matches the version_override_present warning

        strict_match = STRICT_PACKAGE_REF.match(tag)
        if not strict_match:
            # Not the standard Include-then-Version attribute form — including a nested
            # <Version> child element (matches the nested_version_element warning) — left
            # untouched rather than stripped.
            return tag

        count += 1
        return f'<PackageReference Include="{strict_match.group("id")}"' + tag[strict_match.end() :]

    new_text = BROAD_PACKAGE_REF_TAG.sub(_strip_tag, text)
    return new_text, count


def print_bumps(packages: list[PackageEntry]) -> int:
    """Print one BUMPED line per version upgrade and return the total bump count."""
    bumped_count = 0
    for package in packages:
        for occurrence in package["occurrences"]:
            if not occurrence["will_upgrade"]:
                continue

            bumped_count += 1
            print(
                f'BUMPED {package["id"]}: {occurrence["version"]} -> '
                f'{package["resolved_version"]} in {occurrence["csproj"]}'
            )

    return bumped_count


def print_warnings(warnings: list[ReferenceWarning]) -> None:
    """Print one WARNING line per unrecognized/VersionOverride PackageReference, left untouched."""
    for warning in warnings:
        print(f'WARNING: {warning["type"]} — {warning["csproj"]}:{warning["line"]}', file=sys.stderr)


def print_summary(
    csproj_count: int,
    modified_count: int,
    package_count: int,
    bumped_count: int,
    warning_count: int,
    dockerfiles_patched: int,
) -> None:
    """Print the final human-readable summary block."""
    print("=" * 50)
    print(f".csproj files scanned:      {csproj_count}")
    print(f".csproj files modified:     {modified_count}")
    print(f"Packages centralized:       {package_count}")
    print(f"Packages bumped:            {bumped_count}")
    print(f"Warnings (left untouched):  {warning_count}")
    print(f"Dockerfiles patched:        {dockerfiles_patched}")
    print("=" * 50)
    if bumped_count:
        print("Run `dotnet build` against this service to confirm the bumped packages still work.")


def dockerfile_already_patched(text: str) -> bool:
    """Return True if this Dockerfile already COPYs both CPM props files into the image.

    Checks for the exact COPY lines this script inserts (DOCKERFILE_PROPS_COPY), not just the
    bare filenames — a comment or unrelated line merely mentioning "Directory.Packages.props"
    must not be mistaken for an actual COPY instruction and cause the patch to be skipped.
    """
    copy_lines = DOCKERFILE_PROPS_COPY.strip("\n").split("\n")
    return all(line in text for line in copy_lines)


def patch_dockerfile_text(text: str) -> str | None:
    """Insert the CPM props COPY right after the build stage's `WORKDIR /src` line.

    Returns None if zero or more than one such line is found — the Dockerfile doesn't
    unambiguously match the repo's usual shape (patching the wrong stage would be worse than
    not patching at all) and needs a human to add the COPY by hand.
    """
    matches = list(WORKDIR_SRC_LINE.finditer(text))
    if len(matches) != 1:
        return None
    match = matches[0]
    return text[: match.end()] + DOCKERFILE_PROPS_COPY + text[match.end() :]


def patch_dockerfiles(root: Path, dockerfiles: list[Path], dry_run: bool = False) -> tuple[int, int]:
    """Patch (or, if dry_run, just report) each Dockerfile under root that needs the CPM props
    COPY. Returns (patched_count, warning_count)."""
    patched_count = 0
    warning_count = 0

    for path in dockerfiles:
        text, had_bom = read_text_preserving_bom(path)
        if dockerfile_already_patched(text):
            continue

        rel_path = path.relative_to(root).as_posix()
        patched_text = patch_dockerfile_text(text)
        if patched_text is None:
            print(
                f"WARNING: Dockerfile {rel_path} has no single recognizable /src WORKDIR — add "
                "the Directory.Packages.props/Directory.Build.props COPY by hand",
                file=sys.stderr,
            )
            warning_count += 1
            continue

        if dry_run:
            print(f"[DRY RUN] Would patch Dockerfile: {rel_path}")
        else:
            write_text_preserving_bom(path, patched_text, had_bom)
            print(f"Patched Dockerfile: {rel_path}")
        patched_count += 1

    return patched_count, warning_count


def apply_changes(root: Path, csproj_files: list[Path], packages: list[PackageEntry]) -> tuple[int, int, int]:
    """Write Directory.Packages.props, Directory.Build.props, stripped .csproj files, and patch
    any Dockerfile under root to COPY the props files before restore/build. Returns
    (modified_csproj_count, dockerfiles_patched_count, dockerfile_warning_count)."""
    props_path = root / "Directory.Packages.props"
    write_text_preserving_bom(props_path, build_directory_packages_props(packages), had_bom=True)
    print(f"Wrote {props_path}")

    build_props_path = root / "Directory.Build.props"
    if build_props_path.exists():
        existing_text, had_bom = read_text_preserving_bom(build_props_path)
        patched_text, changed = patch_directory_build_props(existing_text)
        if changed:
            write_text_preserving_bom(build_props_path, patched_text, had_bom)
            print("Added NU1507 suppression to existing Directory.Build.props.")
        else:
            print("Directory.Build.props already suppresses NU1507 — left unchanged.")
    else:
        write_bytes_atomic(build_props_path, DIRECTORY_BUILD_PROPS_TEMPLATE.encode("utf-8"))
        print(f"Wrote {build_props_path}")

    modified_count = 0
    for path in csproj_files:
        text, had_bom = read_text_preserving_bom(path)
        new_text, count = strip_versions(text)
        if count == 0:
            continue

        write_text_preserving_bom(path, new_text, had_bom)
        modified_count += 1
        print(f"Stripped Version from {count} PackageReference(s) in {path.relative_to(root).as_posix()}")

    dockerfiles_patched, dockerfile_warning_count = patch_dockerfiles(root, find_dockerfiles(root))
    return modified_count, dockerfiles_patched, dockerfile_warning_count


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert one service's .csproj files to NuGet Central Package Management."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="Directory to convert recursively (default: current directory)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Regenerate Directory.Packages.props even if already centrally managed",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the plan without writing any files",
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

    if check_already_centrally_managed(root) and not args.force:
        props_path = root / "Directory.Packages.props"
        print(f"Directory.Packages.props already exists at {props_path} with ManagePackageVersionsCentrally=true.")
        print("No changes made. Re-run with --force to regenerate from the current set of .csproj files.")
        return 0

    packages, warnings = build_package_report(csproj_files, root)
    print_warnings(warnings)
    bumped_count = print_bumps(packages)

    modified_csproj_paths = {
        occurrence["csproj"] for package in packages for occurrence in package["occurrences"]
    }

    if args.dry_run:
        dockerfiles_patched, dockerfile_warning_count = patch_dockerfiles(root, find_dockerfiles(root), dry_run=True)
        print("[DRY RUN] No files will be written.")
        print_summary(
            len(csproj_files),
            len(modified_csproj_paths),
            len(packages),
            bumped_count,
            len(warnings) + dockerfile_warning_count,
            dockerfiles_patched,
        )
        return 0

    try:
        modified_count, dockerfiles_patched, dockerfile_warning_count = apply_changes(root, csproj_files, packages)
    except OSError as exc:
        print(f"ERROR: failed to write {exc.filename}: {exc}", file=sys.stderr)
        print(
            "Any 'Wrote ...' / 'Stripped Version ...' lines printed above this error already "
            "succeeded; nothing else was touched. Resolve the error above and re-run with --force.",
            file=sys.stderr,
        )
        return 1

    print_summary(
        len(csproj_files),
        modified_count,
        len(packages),
        bumped_count,
        len(warnings) + dockerfile_warning_count,
        dockerfiles_patched,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
