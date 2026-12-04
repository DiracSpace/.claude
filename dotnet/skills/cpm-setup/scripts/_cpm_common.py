"""Shared helpers for the cpm-setup skill's scripts: .csproj/Dockerfile discovery, NuGet
version parsing/sorting, and PackageReference classification.

Imported by scan-packages.py, apply-cpm.py, and verify-build.py — not meant to be run directly.
"""

import re
from collections import Counter
from pathlib import Path
from typing import TypedDict

EXCLUDED_DIR_NAMES = {"bin", "obj"}


class RawOccurrence(TypedDict):
    """A single PackageReference match, not yet attributed to a specific .csproj."""

    id: str
    version: str
    line: int


class RawWarning(TypedDict):
    """A single warning-worthy PackageReference match, not yet attributed to a specific .csproj."""

    type: str
    line: int
    raw: str


class ReferenceWarning(RawWarning):
    """A RawWarning attributed to the .csproj file it was found in."""

    csproj: str


class AttributedOccurrence(RawOccurrence):
    """A RawOccurrence attributed to the .csproj file it was found in."""

    csproj: str


class ScanResult(TypedDict):
    """Occurrences/warnings found in a single .csproj file, tagged with its relative path."""

    rel_path: str
    occurrences: list[RawOccurrence]
    warnings: list[ReferenceWarning]


class PackageOccurrence(TypedDict):
    """One .csproj's reference to a centrally-managed package, post version-resolution."""

    csproj: str
    line: int
    version: str
    will_upgrade: bool


class PackageEntry(TypedDict):
    """A single package's aggregated report across every .csproj that references it."""

    id: str
    resolved_version: str
    distinct_versions: list[str]
    casing_variants: list[str]
    occurrences: list[PackageOccurrence]


# Repo-wide confirmed fact: PackageReference is always Include="id" Version="version",
# in that order, attribute form. This regex targets exactly that opening-tag substring.
STRICT_PACKAGE_REF = re.compile(
    r'<PackageReference\s+Include="(?P<id>[^"]+)"\s+Version="(?P<version>[^"]+)"'
)

# Matches the opening tag of any PackageReference, self-closing or not, so every
# occurrence can be classified (strict match, already-managed, or an anomaly).
BROAD_PACKAGE_REF_TAG = re.compile(r"<PackageReference\b[^>]*>")

MANAGE_CENTRALLY_TRUE = re.compile(
    r"<ManagePackageVersionsCentrally>\s*true\s*</ManagePackageVersionsCentrally>",
    re.IGNORECASE,
)

XML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)

CLOSING_PACKAGE_REFERENCE_TAG = re.compile(r"</PackageReference\s*>")


def find_comment_spans(text: str) -> list[tuple[int, int]]:
    """Return (start, end) character offsets for every XML comment in text."""
    return [(match.start(), match.end()) for match in XML_COMMENT.finditer(text)]


def is_within_any_span(position: int, spans: list[tuple[int, int]]) -> bool:
    """Return True if position falls inside any of the given (start, end) spans."""
    return any(start <= position < end for start, end in spans)


def find_csproj_files(root: Path) -> list[Path]:
    """Recursively find .csproj files under root, skipping bin/obj output directories."""
    return sorted(
        path
        for path in root.rglob("*.csproj")
        if not EXCLUDED_DIR_NAMES.intersection(path.relative_to(root).parts)
    )


def find_dockerfiles(root: Path) -> list[Path]:
    """Recursively find Dockerfile(s) under root, skipping bin/obj output directories."""
    return sorted(
        path
        for path in root.rglob("Dockerfile*")
        if not EXCLUDED_DIR_NAMES.intersection(path.relative_to(root).parts)
    )


def read_text_preserving_bom(path: Path) -> tuple[str, bool]:
    """Read a file's text, detecting a UTF-8 BOM without translating line endings."""
    raw = path.read_bytes()
    had_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig" if had_bom else "utf-8")
    return text, had_bom


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write bytes to path via a temp file + atomic replace, so a failed write never leaves a half-written file."""
    tmp_path = path.with_name(f"{path.name}.tmp")
    tmp_path.write_bytes(data)
    tmp_path.replace(path)


def write_text_preserving_bom(path: Path, text: str, had_bom: bool) -> None:
    """Write text back to path, restoring a UTF-8 BOM prefix if the original file had one."""
    prefix = "﻿" if had_bom else ""
    write_bytes_atomic(path, (prefix + text).encode("utf-8"))


def parse_nuget_version(version: str) -> tuple[tuple[int, int, int, int], str | None]:
    """Parse a NuGet version string into a 4-part release tuple and an optional prerelease label."""
    release_and_prerelease = version.split("+", 1)[0]
    release_part, _, prerelease = release_and_prerelease.partition("-")

    segments = release_part.split(".")[:4]
    numeric_segments = [int(segment) if segment.isdigit() else 0 for segment in segments]
    numeric_segments += [0] * (4 - len(numeric_segments))
    release = (numeric_segments[0], numeric_segments[1], numeric_segments[2], numeric_segments[3])

    return release, prerelease or None


def _prerelease_sort_key(prerelease: str) -> tuple:
    """Rank numeric dot-separated identifiers before alphanumeric ones, per SemVer 2.0.0 precedence."""
    return tuple((0, int(part)) if part.isdigit() else (1, part) for part in prerelease.split("."))


def version_sort_key(version: str) -> tuple:
    """Sort key where a higher release always wins, and no-prerelease outranks same-release prerelease."""
    release, prerelease = parse_nuget_version(version)
    has_no_prerelease = prerelease is None
    prerelease_key = () if prerelease is None else _prerelease_sort_key(prerelease)
    return (release, has_no_prerelease, prerelease_key)


def highest_version(versions: list[str]) -> str:
    """Return the highest of a list of NuGet version strings using proper precedence."""
    return max(versions, key=version_sort_key)


def versions_equal(a: str, b: str) -> bool:
    """Compare two NuGet version strings for equality, ignoring cosmetic differences like '8.0' vs '8.0.0'."""
    release_a, prerelease_a = parse_nuget_version(a)
    release_b, prerelease_b = parse_nuget_version(b)
    return release_a == release_b and prerelease_a == prerelease_b


def canonical_casing(raw_ids: list[str]) -> str:
    """Pick the most common casing among occurrences of the same package id; ties broken alphabetically."""
    counts = Counter(raw_ids)
    max_count = max(counts.values())
    return min(id_ for id_, count in counts.items() if count == max_count)


def _has_nested_version_element(text: str, tag_end: int) -> bool:
    """Return True if a <Version> child element appears before this tag's closing </PackageReference>."""
    close_match = CLOSING_PACKAGE_REFERENCE_TAG.search(text, tag_end)
    if not close_match:
        return False
    return "<Version" in text[tag_end : close_match.start()]


def classify_package_references(text: str) -> tuple[list[RawOccurrence], list[RawWarning]]:
    """Return (occurrences, warnings) for every PackageReference tag found in text.

    A tag with a VersionOverride= attribute is routed to warnings (never occurrences) so
    callers — including any code that rewrites file text — leave it untouched rather than
    stripping its Version alongside the override.

    A non-self-closing tag whose Version is instead specified via a nested <Version> child
    element (rather than the Version= attribute) is also routed to warnings — it is a live,
    per-project version pin that STRICT_PACKAGE_REF cannot see, so treating it as already
    centrally managed would leave it un-centralized and un-stripped, and later break the
    build once ManagePackageVersionsCentrally is set (NuGet forbids explicit version metadata,
    attribute or element form, without VersionOverride).

    A tag inside an XML comment (e.g. a deliberately disabled PackageReference) is skipped
    entirely — it's dead code, not a real reference, so it contributes to neither occurrences
    nor warnings and callers that rewrite file text must leave it byte-for-byte untouched.
    """
    occurrences: list[RawOccurrence] = []
    warnings: list[RawWarning] = []
    comment_spans = find_comment_spans(text)

    for match in BROAD_PACKAGE_REF_TAG.finditer(text):
        if is_within_any_span(match.start(), comment_spans):
            continue

        tag = match.group(0)
        line = text.count("\n", 0, match.start()) + 1

        if "VersionOverride=" in tag:
            # Checked before the strict match below: a tag with both Version and
            # VersionOverride must still be flagged, not silently treated as a
            # normal occurrence with the override left untouched.
            warnings.append({"type": "version_override_present", "line": line, "raw": tag})
            continue

        strict_match = STRICT_PACKAGE_REF.match(tag)
        if strict_match:
            occurrences.append(
                {"id": strict_match.group("id"), "version": strict_match.group("version"), "line": line}
            )
        elif not tag.endswith("/>") and _has_nested_version_element(text, match.end()):
            warnings.append({"type": "nested_version_element", "line": line, "raw": tag})
        elif 'Include="' in tag and "Version=" not in tag:
            continue  # already centrally managed for this package
        else:
            warnings.append({"type": "unrecognized_package_reference", "line": line, "raw": tag})

    return occurrences, warnings


def scan_csproj(path: Path, root: Path) -> ScanResult:
    """Scan a single .csproj file and return its occurrences/warnings, tagged with its relative path."""
    text, _ = read_text_preserving_bom(path)
    occurrences, raw_warnings = classify_package_references(text)
    rel_path = path.relative_to(root).as_posix()

    warnings: list[ReferenceWarning] = [{**warning, "csproj": rel_path} for warning in raw_warnings]

    return {"rel_path": rel_path, "occurrences": occurrences, "warnings": warnings}


def build_package_report(csproj_files: list[Path], root: Path) -> tuple[list[PackageEntry], list[ReferenceWarning]]:
    """Aggregate every PackageReference occurrence across csproj_files into a per-package report."""
    by_lower_id: dict[str, list[AttributedOccurrence]] = {}
    all_warnings: list[ReferenceWarning] = []

    for path in csproj_files:
        scanned = scan_csproj(path, root)
        all_warnings.extend(scanned["warnings"])

        for occurrence in scanned["occurrences"]:
            entries = by_lower_id.setdefault(occurrence["id"].lower(), [])
            entries.append({**occurrence, "csproj": scanned["rel_path"]})

    packages: list[PackageEntry] = []
    for _, entries in sorted(by_lower_id.items()):
        raw_ids = [entry["id"] for entry in entries]
        versions = [entry["version"] for entry in entries]
        resolved_version = highest_version(versions)
        distinct_versions = sorted(set(versions), key=version_sort_key)
        casing_variants = sorted(set(raw_ids)) if len(set(raw_ids)) > 1 else []

        occurrences: list[PackageOccurrence] = [
            {
                "csproj": entry["csproj"],
                "line": entry["line"],
                "version": entry["version"],
                "will_upgrade": not versions_equal(entry["version"], resolved_version),
            }
            for entry in entries
        ]

        packages.append(
            {
                "id": canonical_casing(raw_ids),
                "resolved_version": resolved_version,
                "distinct_versions": distinct_versions,
                "casing_variants": casing_variants,
                "occurrences": occurrences,
            }
        )

    return packages, all_warnings


def check_already_centrally_managed(root: Path) -> bool:
    """Return True if root already has a Directory.Packages.props with ManagePackageVersionsCentrally=true."""
    props_path = root / "Directory.Packages.props"
    if not props_path.exists():
        return False

    text, _ = read_text_preserving_bom(props_path)
    return MANAGE_CENTRALLY_TRUE.search(text) is not None
