import json

import pytest
from guard_helpers import place_lockfile
from lockfiles import NPM, NUGET, PUB, PYPI, LockfileError, Package, canonical_ecosystem, find_lockfile, read_lockfile


def keys(packages: list[Package]) -> dict[str, bool]:
    return {p.key: p.registry for p in packages}


def test_pnpm_v9_reads_every_package_and_marks_non_registry_sources(tmp_path):
    packages = read_lockfile(place_lockfile(tmp_path, "pnpm-lock-v9.yaml", "pnpm-lock.yaml"))

    assert keys(packages) == {
        "npm:@types/node@20.11.0": True,
        "npm:forked@https://codeload.github.com/someone/forked/tar.gz/0123abc": False,
        "npm:is-number@6.0.0": True,
        "npm:is-odd@3.0.1": True,
        "npm:private-lib@2.0.0": False,
        "npm:react-dom@18.2.0": True,
        "npm:undici-types@5.26.5": True,
    }


def test_pnpm_v6_strips_the_leading_slash_and_peer_suffix(tmp_path):
    packages = read_lockfile(place_lockfile(tmp_path, "pnpm-lock-v6.yaml", "pnpm-lock.yaml"))

    assert keys(packages) == {
        "npm:@babel/core@7.24.0": True,
        "npm:is-number@6.0.0": True,
        "npm:local-thing@file:../local-thing": False,
    }


def test_pnpm_lockfile_older_than_v6_is_refused(tmp_path):
    path = tmp_path / "pnpm-lock.yaml"
    path.write_text("lockfileVersion: 5.4\n\npackages:\n\n  /is-odd/3.0.1:\n    dev: false\n", encoding="utf-8")

    with pytest.raises(LockfileError, match="too old"):
        read_lockfile(path)


def test_uv_lock_skips_the_project_and_editables_and_marks_git_sources(tmp_path):
    packages = read_lockfile(place_lockfile(tmp_path, "uv.lock", "uv.lock"))

    assert keys(packages) == {"PyPI:mylib@0.2.0": False, "PyPI:requests@2.32.3": True}


def test_pubspec_lock_skips_sdk_packages_and_marks_git_sources(tmp_path):
    packages = read_lockfile(place_lockfile(tmp_path, "pubspec.lock", "pubspec.lock"))

    assert keys(packages) == {"Pub:async@2.11.0": True, "Pub:my_fork@0.1.0": False}


def test_nuget_lockfile_skips_projects_and_merges_frameworks(tmp_path):
    packages = read_lockfile(place_lockfile(tmp_path, "packages.lock.json", "packages.lock.json"))

    assert keys(packages) == {"NuGet:Newtonsoft.Json@13.0.3": True, "NuGet:System.Text.Json@8.0.0": True}


def test_project_assets_reads_package_libraries_only(tmp_path):
    packages = read_lockfile(place_lockfile(tmp_path, "project.assets.json", "obj/project.assets.json"))

    assert keys(packages) == {"NuGet:Newtonsoft.Json@13.0.3": True}


def test_unknown_lockfile_name_is_refused(tmp_path):
    path = tmp_path / "package-lock.json"
    path.write_text("{}", encoding="utf-8")

    with pytest.raises(LockfileError, match="not a supported lockfile"):
        read_lockfile(path)


def test_find_lockfile_walks_up_and_looks_inside_obj(tmp_path):
    place_lockfile(tmp_path, "project.assets.json", "api/obj/project.assets.json")
    place_lockfile(tmp_path, "uv.lock", "uv.lock")
    nested = tmp_path / "api" / "src"
    nested.mkdir(parents=True)

    assert find_lockfile(nested) == tmp_path / "api" / "obj" / "project.assets.json"
    assert find_lockfile(tmp_path / "other") == tmp_path / "uv.lock"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("npm", NPM), ("pnpm", NPM), ("pypi", PYPI), ("uv", PYPI), ("dart", PUB), ("nuget", NUGET)],
)
def test_canonical_ecosystem_accepts_aliases(value, expected):
    assert canonical_ecosystem(value) == expected


def test_canonical_ecosystem_rejects_unknown_names():
    with pytest.raises(LockfileError, match="unknown ecosystem"):
        canonical_ecosystem("cargo")


def test_dotnet_tool_manifest_is_found_in_config_and_read(tmp_path):
    manifest = tmp_path / ".config" / "dotnet-tools.json"
    manifest.parent.mkdir()
    tools = {"dotnet-ef": {"version": "8.0.4", "commands": ["dotnet-ef"]}, "broken": {}}
    manifest.write_text(json.dumps({"version": 1, "isRoot": True, "tools": tools}), encoding="utf-8")

    found = find_lockfile(tmp_path / "src", ("dotnet-tools.json",))

    assert found == manifest
    assert read_lockfile(manifest) == [Package(NUGET, "dotnet-ef", "8.0.4")]
