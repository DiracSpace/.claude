"""Unit tests for scan-analysis.py: JSON shape, hazard detection, and override reporting."""

import pytest
from _analysis_common import (
    AnalysisSetupError,
    render_codeanalysis_props,
    upsert_editorconfig_text,
)
from conftest import make_csproj

REPORT_KEYS = {
    "root",
    "config_root",
    "solutions",
    "current_level",
    "projects",
    "existing",
    "team_baseline",
    "hazards",
    "warnings",
    "idempotency",
}


def hazard_types(report):
    return {hazard["type"] for hazard in report["hazards"]}


def test_scan_emits_valid_report_shape(scan_module, make_service):
    # Arrange
    service_root = make_service()

    # Act
    report = scan_module.build_report(service_root)

    # Assert
    assert set(report.keys()) == REPORT_KEYS
    assert report["config_root"] == "src"
    assert report["current_level"] is None
    assert report["idempotency"]["already_configured"] is False
    assert len(report["projects"]) == 1
    assert report["projects"][0]["target_frameworks"] == ["net8.0"]


def test_scan_detects_azure_functions_hazard(scan_module, make_service):
    # Arrange
    service_root = make_service(functions_project=True)

    # Act
    report = scan_module.build_report(service_root)

    # Assert
    assert "azure_functions_worker" in hazard_types(report)


def test_scan_detects_legacy_tree_outside_config_root(scan_module, make_service):
    # Arrange
    service_root = make_service(legacy_project=True)

    # Act
    report = scan_module.build_report(service_root)

    # Assert
    legacy = [
        h for h in report["hazards"] if h["type"] == "legacy_tree_outside_config_root"
    ]
    assert len(legacy) == 1
    assert legacy[0]["path"] == "legacy/Old.Api/Old.Api.csproj"
    assert "mixed_target_frameworks" not in hazard_types(
        report
    )  # legacy csproj not scanned


def test_scan_detects_grpc_hazard(scan_module, make_service):
    # Arrange
    service_root = make_service()
    make_csproj(
        service_root / "src" / "Grpc.Api" / "Grpc.Api.csproj",
        extra_items=(
            "  <ItemGroup>\n"
            '    <Protobuf Include="Protos/v1/things.proto" GrpcServices="Both" />\n'
            "  </ItemGroup>\n"
        ),
    )

    # Act
    report = scan_module.build_report(service_root)

    # Assert
    assert "grpc_codegen" in hazard_types(report)


def test_scan_reports_preexisting_csproj_analysis_properties(scan_module, make_service):
    # Arrange — DiracSpace.Services.ChangeLog shape: TreatWarningsAsErrors already in the csproj
    service_root = make_service()
    make_csproj(
        service_root / "src" / "Strict.Api" / "Strict.Api.csproj",
        extra_properties="    <TreatWarningsAsErrors>true</TreatWarningsAsErrors>\n",
    )

    # Act
    report = scan_module.build_report(service_root)

    # Assert
    overrides = [
        w
        for w in report["warnings"]
        if w["type"] == "preexisting_csproj_analysis_property"
    ]
    assert len(overrides) == 1
    assert "TreatWarningsAsErrors=true" in overrides[0]["detail"]


def test_scan_flags_resharper_editorconfig_keys(scan_module, make_service):
    # Arrange — DiracSpace.Services.Tenant shape
    service_root = make_service(
        editorconfig="[*]\nresharper_csharp_max_line_length = 587\n"
    )

    # Act
    report = scan_module.build_report(service_root)

    # Assert
    assert "resharper_editorconfig_keys" in hazard_types(report)


def test_scan_flags_mixed_target_frameworks(scan_module, make_service):
    # Arrange
    service_root = make_service()
    make_csproj(service_root / "src" / "Old.Api" / "Old.Api.csproj", tfm="net6.0")

    # Act
    report = scan_module.build_report(service_root)

    # Assert
    mixed = [h for h in report["hazards"] if h["type"] == "mixed_target_frameworks"]
    assert len(mixed) == 1
    assert "net6.0" in mixed[0]["path"]


def test_scan_reports_current_level_and_idempotency_after_apply(
    scan_module, make_service
):
    # Arrange — simulate an apply by writing the three artifacts at their fixed point
    service_root = make_service()
    config_root = service_root / "src"
    (config_root / "CodeAnalysis.props").write_text(
        render_codeanalysis_props("recommended"), encoding="utf-8", newline=""
    )
    dbp = scan_module.upsert_directory_build_props_text(None)
    (config_root / "Directory.Build.props").write_text(
        dbp, encoding="utf-8", newline=""
    )
    ec = upsert_editorconfig_text(None, "recommended")
    (config_root / ".editorconfig").write_text(ec, encoding="utf-8", newline="")

    # Act
    report = scan_module.build_report(service_root)

    # Assert
    assert report["current_level"] == "recommended"
    assert report["idempotency"]["already_configured"] is True


def test_scan_reports_the_team_baseline(scan_module, make_service):
    # Arrange
    service_root = make_service()

    # Act
    report = scan_module.build_report(service_root)

    # Assert — the team's opt-outs are visible before anyone applies a level
    baseline = report["team_baseline"]
    assert baseline["exists"] is True
    assert "CA1848" in baseline["suppressed_rules"]


def test_scan_reports_baseline_drift_as_not_configured(scan_module, make_service):
    # Arrange — artifacts written against an older, empty baseline
    service_root = make_service()
    config_root = service_root / "src"
    (config_root / "CodeAnalysis.props").write_text(
        render_codeanalysis_props("recommended"), encoding="utf-8", newline=""
    )
    (config_root / "Directory.Build.props").write_text(
        scan_module.upsert_directory_build_props_text(None),
        encoding="utf-8",
        newline="",
    )
    (config_root / ".editorconfig").write_text(
        upsert_editorconfig_text(None, "recommended", baseline_lines=[]),
        encoding="utf-8",
        newline="",
    )

    # Act
    report = scan_module.build_report(service_root)

    # Assert — same level, stale baseline: a re-run is NOT a no-op
    assert report["current_level"] == "recommended"
    assert report["idempotency"]["already_configured"] is False


def test_scan_flags_hand_edited_props(scan_module, make_service):
    # Arrange
    service_root = make_service()
    config_root = service_root / "src"
    edited = render_codeanalysis_props("recommended").replace(
        "8.0-recommended", "9.0-custom"
    )
    (config_root / "CodeAnalysis.props").write_text(
        edited, encoding="utf-8", newline=""
    )

    # Act
    report = scan_module.build_report(service_root)

    # Assert
    assert report["current_level"] is None
    assert report["existing"]["codeanalysis_props"]["hand_edited"] is True
    assert any(w["type"] == "hand_edited_props" for w in report["warnings"])


def test_scan_errors_without_solution(scan_module, tmp_path):
    # Arrange
    bare = tmp_path / "DiracSpace.Services.Bare"
    bare.mkdir()

    # Act / Assert
    with pytest.raises(AnalysisSetupError):
        scan_module.build_report(bare)
