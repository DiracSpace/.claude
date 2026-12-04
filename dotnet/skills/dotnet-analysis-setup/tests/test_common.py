"""Unit tests for _analysis_common.py: level matrix rendering, managed-region editing,
and config-root resolution."""

import pytest
from _analysis_common import (
    DBP_BEGIN,
    DBP_END,
    EC_END,
    GUARD_CONDITION,
    LEVEL_NAMES,
    LEVELS,
    AnalysisSetupError,
    directory_build_props_has_foreign_content,
    ec_begin,
    editorconfig_foreign_line_count,
    extract_analysis_properties,
    extract_target_frameworks,
    load_team_baseline_lines,
    parse_props_level,
    props_is_hand_edited,
    render_codeanalysis_props,
    render_editorconfig_region,
    resolve_config_root,
    team_baseline_rules,
    upsert_directory_build_props_text,
    upsert_editorconfig_text,
)


@pytest.mark.parametrize("level", LEVEL_NAMES)
def test_render_props_is_deterministic_per_level(level):
    # Arrange / Act
    first = render_codeanalysis_props(level)
    second = render_codeanalysis_props(level)

    # Assert
    assert first == second
    assert f"level={level}" in first


@pytest.mark.parametrize("level", LEVEL_NAMES)
def test_render_props_contains_worker_extensions_guard(level):
    # Arrange / Act
    rendered = render_codeanalysis_props(level)

    # Assert
    assert GUARD_CONDITION in rendered


def test_strict_sets_treat_warnings_as_errors_and_nullable():
    # Arrange / Act
    rendered = render_codeanalysis_props("strict")

    # Assert
    assert "<TreatWarningsAsErrors>true</TreatWarningsAsErrors>" in rendered
    assert (
        "<WarningsAsErrors>$(WarningsAsErrors);nullable</WarningsAsErrors>" in rendered
    )
    assert "8.0-all" in rendered


def test_minimum_does_not_enforce_style_or_errors():
    # Arrange / Act
    rendered = render_codeanalysis_props("minimum")

    # Assert
    assert "<TreatWarningsAsErrors>" not in rendered
    assert "EnforceCodeStyleInBuild" not in rendered
    assert "8.0-minimum" in rendered


@pytest.mark.parametrize("level", ["minimum", "recommended"])
def test_non_strict_levels_never_escalate_ca_warnings_to_errors(level):
    # Arrange / Act — guards projects with their own csproj-level TreatWarningsAsErrors
    rendered = render_codeanalysis_props(level)

    # Assert
    assert (
        "<CodeAnalysisTreatWarningsAsErrors>false</CodeAnalysisTreatWarningsAsErrors>"
        in rendered
    )


def test_recommended_style_rules_stay_warnings_under_project_twae():
    # Arrange / Act
    rendered = render_codeanalysis_props("recommended")

    # Assert — every curated IDE rule is exempted from a project-level -warnaserror
    warnings_not_as_errors = (
        "$(WarningsNotAsErrors);IDE0005;IDE0044;IDE0051;IDE0052;IDE0059;IDE0060;IDE1006"
    )
    assert (
        f"<WarningsNotAsErrors>{warnings_not_as_errors}</WarningsNotAsErrors>"
        in rendered
    )


def test_strict_escalates_everything():
    # Arrange / Act — user decision: at strict, CA rules break the build too
    rendered = render_codeanalysis_props("strict")

    # Assert
    assert "CodeAnalysisTreatWarningsAsErrors" not in rendered
    assert "IDE0005" not in rendered  # no style exemptions at strict


@pytest.mark.parametrize("level", LEVEL_NAMES)
def test_analysis_level_suffix_matches_matrix(level):
    # Arrange
    expected = dict(LEVELS[level]["msbuild_properties"])["AnalysisLevel"]

    # Act
    rendered = render_codeanalysis_props(level)

    # Assert
    assert f"<AnalysisLevel>{expected}</AnalysisLevel>" in rendered


def test_parse_props_level_roundtrip():
    # Arrange
    rendered = render_codeanalysis_props("recommended")

    # Act / Assert
    assert parse_props_level(rendered) == "recommended"
    assert props_is_hand_edited(rendered) is False


def test_hand_edited_props_detected():
    # Arrange
    edited = render_codeanalysis_props("recommended").replace("true", "false", 1)

    # Act / Assert
    assert props_is_hand_edited(edited) is True
    assert props_is_hand_edited("<Project></Project>") is True


def test_editorconfig_region_minimum_has_no_style_section():
    # Arrange / Act — no team overlay, so this sees the level's own contribution alone
    lines = render_editorconfig_region("minimum", include_root=True, baseline_lines=[])

    # Assert
    assert "[*.cs]" not in lines
    assert "root = true" in lines
    assert lines[0] == ec_begin("minimum")
    assert lines[-1] == EC_END


def test_editorconfig_region_strict_flips_style_category():
    # Arrange / Act
    lines = render_editorconfig_region("strict", include_root=True)

    # Assert
    assert "dotnet_analyzer_diagnostic.category-Style.severity = warning" in lines
    assert "dotnet_diagnostic.IDE0055.severity = warning" in lines


@pytest.mark.parametrize("level", LEVEL_NAMES)
def test_editorconfig_region_exempts_generated_code(level):
    # Arrange / Act
    lines = render_editorconfig_region(level, include_root=True)

    # Assert
    assert "[**/Migrations/**.cs]" in lines
    assert "[*.Designer.cs]" in lines
    assert "[*.generated.cs]" in lines


@pytest.mark.parametrize("level", LEVEL_NAMES)
def test_team_baseline_ships_ca1848_suppression_at_every_level(level):
    # Arrange / Act — the shipped template, not an injected one
    lines = render_editorconfig_region(level, include_root=True)

    # Assert
    assert "dotnet_diagnostic.CA1848.severity = none" in lines


def test_team_baseline_template_is_valid():
    # Arrange / Act — a malformed shipped template must fail here, not in a service's file
    lines = load_team_baseline_lines()

    # Assert — starts at the first section header; the maintainer header block is dropped
    assert ("CA1848", "none") in team_baseline_rules(lines)
    assert lines[0] == "[*.cs]"
    assert lines[-1].strip()
    assert not any("maintainer documentation" in line for line in lines)


@pytest.mark.parametrize("level", LEVEL_NAMES)
def test_team_baseline_lands_after_level_rules_so_it_wins(level):
    # Arrange
    baseline = ["[*.cs]", "dotnet_diagnostic.IDE0060.severity = none"]

    # Act
    lines = render_editorconfig_region(
        level, include_root=True, baseline_lines=baseline
    )

    # Assert — later editorconfig keys win, so the opt-out must sit below the level's rules
    assert "dotnet_diagnostic.IDE0060.severity = none" in lines
    if "dotnet_diagnostic.IDE0060.severity = warning" in lines:
        assert lines.index(
            "dotnet_diagnostic.IDE0060.severity = warning"
        ) < lines.index("dotnet_diagnostic.IDE0060.severity = none")


def test_team_baseline_stays_inside_the_managed_region():
    # Arrange / Act
    text = upsert_editorconfig_text(
        "[*.cs]\nindent_size = 4\n",
        "recommended",
        baseline_lines=["[*.cs]", "dotnet_diagnostic.CA1848.severity = none"],
    )

    # Assert — a re-apply replaces it wholesale, so it must not leak below END
    assert text.index("dotnet_diagnostic.CA1848.severity = none") < text.index(EC_END)
    assert text.index(EC_END) < text.index("indent_size = 4")


def test_team_baseline_change_is_picked_up_by_reapply():
    # Arrange — the same level, an edited baseline
    before = upsert_editorconfig_text(None, "recommended", baseline_lines=[])
    edited = ["[*.cs]", "dotnet_diagnostic.CA1848.severity = none"]

    # Act
    after = upsert_editorconfig_text(before, "recommended", baseline_lines=edited)

    # Assert — apply diffs on content, so this is what makes a same-level re-run non-noop
    assert after != before
    assert "dotnet_diagnostic.CA1848.severity = none" in after
    assert after.count(EC_END) == 1


def test_team_baseline_empty_renders_no_overlay_block():
    # Arrange / Act — someone deleted the template; a service must still be configurable
    lines = render_editorconfig_region(
        "recommended", include_root=True, baseline_lines=[]
    )

    # Assert
    assert not any("Team baseline" in line for line in lines)
    assert lines[-1] == EC_END


def test_load_team_baseline_drops_header_block_and_normalizes(tmp_path):
    # Arrange — a maintainer header, then the embeddable content with its own rule comment
    path = tmp_path / "team-baseline.editorconfig"
    path.write_text(
        "\n# how to maintain this file\r\n\r\n"
        "[*.cs]\r\n# why CA1848 is off\r\ndotnet_diagnostic.CA1848.severity = none\n\n\n",
        encoding="utf-8",
        newline="",
    )

    # Act
    lines = load_team_baseline_lines(path)

    # Assert — CRLF normalized, header and blank edges dropped, rule comment kept
    assert lines == [
        "[*.cs]",
        "# why CA1848 is off",
        "dotnet_diagnostic.CA1848.severity = none",
    ]
    assert team_baseline_rules(lines) == [("CA1848", "none")]


def test_load_team_baseline_missing_file_is_empty(tmp_path):
    # Arrange / Act / Assert
    assert load_team_baseline_lines(tmp_path / "absent.editorconfig") == []


@pytest.mark.parametrize(
    ("content", "match"),
    [
        ("root = true\n[*.cs]\n", "root"),
        ("# END code-analysis\n", "truncate"),
        ("[*.cs]\nthis is not a key\n", "key = value"),
    ],
)
def test_load_team_baseline_rejects_unsafe_content(tmp_path, content, match):
    # Arrange
    path = tmp_path / "team-baseline.editorconfig"
    path.write_text(content, encoding="utf-8")

    # Act / Assert — refuse rather than write a broken .editorconfig
    with pytest.raises(AnalysisSetupError, match=match):
        load_team_baseline_lines(path)


def test_upsert_editorconfig_inserts_region_above_existing_keys():
    # Arrange — replica of the Forms/Analytics/Jobs suppression file
    existing = "[*.{cs,vb}]\ndotnet_style_prefer_collection_expression = never\n"

    # Act
    updated = upsert_editorconfig_text(existing, "recommended")

    # Assert — foreign key survives and appears AFTER the managed region, so it wins
    assert updated.index(EC_END) < updated.index(
        "dotnet_style_prefer_collection_expression"
    )
    assert "root = true" in updated


def test_upsert_editorconfig_respects_preexisting_root_declaration():
    # Arrange
    existing = "root = true\n\n[*.cs]\nindent_size = 4\n"

    # Act
    updated = upsert_editorconfig_text(existing, "recommended")

    # Assert — no duplicate root, and the region sits after the original declaration
    assert updated.count("root = true") == 1
    assert updated.index("root = true") < updated.index(ec_begin("recommended"))
    assert "indent_size = 4" in updated


def test_upsert_editorconfig_level_switch_replaces_only_managed_region():
    # Arrange
    existing = "[*.{cs,vb}]\ndotnet_style_prefer_collection_expression = never\n"
    recommended = upsert_editorconfig_text(existing, "recommended")

    # Act
    strict = upsert_editorconfig_text(recommended, "strict")

    # Assert
    assert ec_begin("strict") in strict
    assert ec_begin("recommended") not in strict
    assert "dotnet_style_prefer_collection_expression = never" in strict
    assert strict.count(EC_END) == 1


def test_upsert_editorconfig_preserves_crlf():
    # Arrange
    existing = "[*.cs]\r\nindent_size = 4\r\n"

    # Act
    updated = upsert_editorconfig_text(existing, "minimum")

    # Assert — no bare-LF lines introduced into a CRLF file
    assert "\r\n" in updated
    assert "\n" not in updated.replace("\r\n", "")


def test_upsert_directory_build_props_preserves_foreign_content():
    # Arrange — replica of the Instances NU1507 file
    existing = (
        "<Project>\n"
        "  <PropertyGroup>\n"
        "    <NoWarn>$(NoWarn);NU1507</NoWarn>\n"
        "  </PropertyGroup>\n"
        "</Project>\n"
    )

    # Act
    updated = upsert_directory_build_props_text(existing)

    # Assert
    assert "NU1507" in updated
    assert DBP_BEGIN in updated
    assert updated.index("NU1507") < updated.index(DBP_BEGIN)
    assert updated.count(DBP_END) == 1


def test_upsert_directory_build_props_is_idempotent():
    # Arrange
    first = upsert_directory_build_props_text(None)

    # Act
    second = upsert_directory_build_props_text(first)

    # Assert
    assert first == second


def test_upsert_directory_build_props_rejects_malformed_file():
    # Arrange / Act / Assert
    with pytest.raises(AnalysisSetupError):
        upsert_directory_build_props_text("<Project>\n  <PropertyGroup />\n")


def test_foreign_content_detection():
    # Arrange
    managed_only = upsert_directory_build_props_text(None)
    with_foreign = upsert_directory_build_props_text(
        "<Project>\n  <PropertyGroup><NoWarn>NU1507</NoWarn></PropertyGroup>\n</Project>\n"
    )

    # Act / Assert
    assert directory_build_props_has_foreign_content(managed_only) is False
    assert directory_build_props_has_foreign_content(with_foreign) is True


def test_editorconfig_foreign_line_count_ignores_managed_region():
    # Arrange
    existing = "[*.cs]\nindent_size = 4\n"
    updated = upsert_editorconfig_text(existing, "recommended")

    # Act / Assert
    assert editorconfig_foreign_line_count(updated) == 2


def test_resolve_config_root_prefers_src_solution(make_service):
    # Arrange
    service_root = make_service()

    # Act / Assert
    assert resolve_config_root(service_root) == service_root / "src"


def test_resolve_config_root_flat_layout(make_service):
    # Arrange — DiracSpace.Services.DevOps shape: solution at the service root, no src/
    service_root = make_service(flat=True)

    # Act / Assert
    assert resolve_config_root(service_root) == service_root


def test_resolve_config_root_ignores_vs_directory(tmp_path):
    # Arrange — only a stale solution under .vs/ exists
    service_root = tmp_path / "DiracSpace.Services.Stale"
    stale = service_root / "src" / ".vs" / "Stale.slnx"
    stale.parent.mkdir(parents=True)
    stale.write_text("", encoding="utf-8")

    # Act / Assert
    with pytest.raises(AnalysisSetupError):
        resolve_config_root(service_root)


def test_resolve_config_root_shallowest_wins(make_service):
    # Arrange — DiracSpace.Services.Identity shape: an extra nested per-project solution
    service_root = make_service(
        project_names=("DiracSpace.Services.Fake.Api", "Nested.Web")
    )
    nested = service_root / "src" / "Nested.Web" / "Nested.Web.sln"
    nested.write_text("", encoding="utf-8")

    # Act / Assert
    assert resolve_config_root(service_root) == service_root / "src"


def test_extract_analysis_properties_finds_overrides():
    # Arrange
    text = (
        "<Project><PropertyGroup>"
        "<TreatWarningsAsErrors>true</TreatWarningsAsErrors>"
        "<LangVersion>latest</LangVersion>"
        "</PropertyGroup></Project>"
    )

    # Act
    properties = extract_analysis_properties(text)

    # Assert
    assert properties == {"TreatWarningsAsErrors": "true", "LangVersion": "latest"}


def test_extract_target_frameworks_single_and_multi():
    # Arrange / Act / Assert
    assert extract_target_frameworks("<TargetFramework>net8.0</TargetFramework>") == [
        "net8.0"
    ]
    assert extract_target_frameworks(
        "<TargetFrameworks>net8.0;net6.0</TargetFrameworks>"
    ) == ["net6.0", "net8.0"]
    assert extract_target_frameworks("<Project />") == []
