import json

import pytest
from guard_helpers import place_lockfile
from lockfiles import (
    NPM,
    NUGET,
    PUB,
    PUBLIC_NUGET_FEED,
    PYPI,
    LockfileError,
    Package,
    canonical_ecosystem,
    find_lockfile,
    nuget_feeds,
    read_lockfile,
)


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


def test_nuget_assets_file_lists_the_feeds_its_restore_used(tmp_path):
    lockfile = place_lockfile(tmp_path, "project.assets.json", "obj/project.assets.json")

    assert nuget_feeds(lockfile) == [PUBLIC_NUGET_FEED, "https://feed.example.com/nuget/v3/index.json"]


def write_nuget_config(path, *lines: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<configuration><packageSources>" + "".join(lines) + "</packageSources></configuration>", "utf-8")


def add(key: str, url: str) -> str:
    return f'<add key="{key}" value="{url}" />'


def test_lockfile_with_no_feeds_reads_the_nuget_config_folders_above_it_then_the_user_one(tmp_path):
    user = tmp_path / "user" / "NuGet.Config"
    write_nuget_config(user, add("shared", "https://shared.example.com/v3/index.json"))
    write_nuget_config(tmp_path / "repo" / "nuget.config", add("team", "https://team.example.com/v3/index.json"))
    lockfile = place_lockfile(tmp_path / "repo" / "src" / "app", "packages.lock.json", "packages.lock.json")

    assert nuget_feeds(lockfile, user_config=user) == [
        "https://shared.example.com/v3/index.json",
        "https://team.example.com/v3/index.json",
    ]


def test_clear_in_a_closer_config_drops_the_feeds_it_inherited(tmp_path):
    user = tmp_path / "user" / "NuGet.Config"
    write_nuget_config(user, add("shared", "https://shared.example.com/v3/index.json"))
    write_nuget_config(
        tmp_path / "repo" / "NuGet.Config", "<clear />", add("team", "https://team.example.com/v3/index.json")
    )
    lockfile = place_lockfile(tmp_path / "repo", "packages.lock.json", "packages.lock.json")

    assert nuget_feeds(lockfile, user_config=user) == ["https://team.example.com/v3/index.json"]


def test_disabled_sources_and_local_folders_are_not_feeds(tmp_path):
    config = tmp_path / "repo" / "nuget.config"
    write_nuget_config(
        config,
        add("off", "https://off.example.com/v3/index.json"),
        add("on", "https://on.example.com/v3/index.json"),
        add("local", "C:/packages"),
    )
    config.write_text(
        config.read_text("utf-8").replace(
            "</configuration>",
            '<disabledPackageSources><add key="off" value="true" /></disabledPackageSources></configuration>',
        ),
        "utf-8",
    )
    lockfile = place_lockfile(tmp_path / "repo", "packages.lock.json", "packages.lock.json")

    assert nuget_feeds(lockfile, user_config=tmp_path / "missing.config") == ["https://on.example.com/v3/index.json"]


def test_a_feed_url_never_carries_a_credential(tmp_path):
    config = tmp_path / "repo" / "nuget.config"
    write_nuget_config(config, add("team", "https://someone:s3cret@team.example.com/v3/index.json"))
    config.write_text(
        config.read_text("utf-8").replace(
            "</configuration>",
            '<packageSourceCredentials><team><add key="Password" value="s3cret" /></team>'
            "</packageSourceCredentials></configuration>",
        ),
        "utf-8",
    )
    lockfile = place_lockfile(tmp_path / "repo", "packages.lock.json", "packages.lock.json")

    feeds = nuget_feeds(lockfile, user_config=tmp_path / "missing.config")

    assert feeds == ["https://team.example.com/v3/index.json"]
    assert "s3cret" not in "".join(feeds)


def test_no_nuget_config_anywhere_means_the_public_feed_only(tmp_path):
    lockfile = place_lockfile(tmp_path / "repo", "packages.lock.json", "packages.lock.json")

    assert nuget_feeds(lockfile, user_config=tmp_path / "missing.config") == [PUBLIC_NUGET_FEED]


def test_a_feed_url_drops_a_query_token(tmp_path):
    config = tmp_path / "repo" / "nuget.config"
    write_nuget_config(config, add("team", "https://team.example.com/v3/index.json?sig=SECRET123"))
    lockfile = place_lockfile(tmp_path / "repo", "packages.lock.json", "packages.lock.json")

    feeds = nuget_feeds(lockfile, user_config=tmp_path / "missing.config")

    assert feeds == ["https://team.example.com/v3/index.json"]


def test_a_feed_with_an_invalid_port_is_not_a_feed(tmp_path):
    config = tmp_path / "repo" / "nuget.config"
    write_nuget_config(
        config,
        add("bad", "https://bad.example.com:abc/v3/index.json"),
        add("ok", "https://ok.example.com/v3/index.json"),
    )
    lockfile = place_lockfile(tmp_path / "repo", "packages.lock.json", "packages.lock.json")

    assert nuget_feeds(lockfile, user_config=tmp_path / "missing.config") == ["https://ok.example.com/v3/index.json"]


def test_an_unreadable_nuget_config_is_refused_with_its_name(tmp_path):
    config = tmp_path / "repo" / "nuget.config"
    config.parent.mkdir()
    config.write_text("<configuration><oops", encoding="utf-8")
    lockfile = place_lockfile(tmp_path / "repo", "packages.lock.json", "packages.lock.json")

    with pytest.raises(LockfileError, match="nuget.config"):
        nuget_feeds(lockfile, user_config=tmp_path / "missing.config")


def test_an_oversized_nuget_config_is_refused(tmp_path):
    config = tmp_path / "repo" / "nuget.config"
    config.parent.mkdir()
    config.write_text("<configuration>" + " " * 2_000_000 + "</configuration>", encoding="utf-8")
    lockfile = place_lockfile(tmp_path / "repo", "packages.lock.json", "packages.lock.json")

    with pytest.raises(LockfileError, match="too large"):
        nuget_feeds(lockfile, user_config=tmp_path / "missing.config")


def test_assets_file_with_only_local_sources_falls_back_to_the_public_feed(tmp_path):
    lockfile = tmp_path / "obj" / "project.assets.json"
    lockfile.parent.mkdir()
    lockfile.write_text(json.dumps({"version": 3, "project": {"restore": {"sources": {"C:/packages": {}}}}}), "utf-8")

    assert nuget_feeds(lockfile) == [PUBLIC_NUGET_FEED]


def test_plain_http_is_a_feed_only_on_the_loopback(tmp_path):
    config = tmp_path / "repo" / "nuget.config"
    write_nuget_config(
        config,
        add("internal", "http://internal.example.com/v3/index.json"),
        add("local", "http://127.0.0.1:5000/v3/index.json"),
        add("secure", "https://secure.example.com/v3/index.json"),
    )
    lockfile = place_lockfile(tmp_path / "repo", "packages.lock.json", "packages.lock.json")

    assert nuget_feeds(lockfile, user_config=tmp_path / "missing.config") == [
        "http://127.0.0.1:5000/v3/index.json",
        "https://secure.example.com/v3/index.json",
    ]
