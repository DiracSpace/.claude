"""Unit tests for apply-analysis.py: artifact creation, merge safety, idempotency,
dry-run, and hand-edit refusal."""

import pytest
from _analysis_common import (
    AnalysisSetupError,
    normalize_newlines,
    render_codeanalysis_props,
)

NU1507_PROPS = (
    "<Project>\r\n"
    "  <PropertyGroup>\r\n"
    "\t<!-- Ignore NuGet multiple sources warning -->\r\n"
    "    <NoWarn>$(NoWarn);NU1507</NoWarn>\r\n"
    "  </PropertyGroup>\r\n"
    "</Project>\r\n"
)
FORMS_EDITORCONFIG = (
    "[*.{cs,vb}]\n# IDE0305\ndotnet_style_prefer_collection_expression = never\n"
)


def apply_level(apply_module, service_root, level, **kwargs):
    return apply_module.run(
        service_root,
        level,
        dry_run=kwargs.get("dry_run", False),
        force=kwargs.get("force", False),
    )


def test_apply_creates_three_files_on_bare_service(apply_module, make_service, capsys):
    # Arrange
    service_root = make_service()
    config_root = service_root / "src"

    # Act
    exit_code = apply_level(apply_module, service_root, "recommended")

    # Assert
    output = capsys.readouterr().out
    assert exit_code == 0
    assert "LEVEL none -> recommended" in output
    assert "Files written: 3" in output
    assert (config_root / "CodeAnalysis.props").exists()
    assert (config_root / "Directory.Build.props").exists()
    assert (config_root / ".editorconfig").exists()


def test_apply_second_run_same_level_is_noop(apply_module, make_service, capsys):
    # Arrange
    service_root = make_service()
    apply_level(apply_module, service_root, "minimum")
    before = (service_root / "src" / "CodeAnalysis.props").read_bytes()

    # Act
    exit_code = apply_level(apply_module, service_root, "minimum")

    # Assert
    output = capsys.readouterr().out
    assert exit_code == 0
    assert "No changes: level 'minimum' already applied" in output
    assert (service_root / "src" / "CodeAnalysis.props").read_bytes() == before


def test_apply_preserves_foreign_directory_build_props_content(
    apply_module, make_service, capsys
):
    # Arrange — DiracSpace.Services.Instances shape
    service_root = make_service(directory_build_props=NU1507_PROPS)

    # Act
    apply_level(apply_module, service_root, "recommended")

    # Assert
    output = capsys.readouterr().out
    updated = (service_root / "src" / "Directory.Build.props").read_text(
        encoding="utf-8"
    )
    assert "NU1507" in updated
    assert "<!-- BEGIN code-analysis -->" in updated
    assert (
        "PRESERVED existing Directory.Build.props content outside managed block"
        in output
    )


def test_apply_inserts_editorconfig_region_above_existing_keys(
    apply_module, make_service, capsys
):
    # Arrange — DiracSpace.Services.Forms shape
    service_root = make_service(editorconfig=FORMS_EDITORCONFIG)

    # Act
    apply_level(apply_module, service_root, "recommended")

    # Assert
    output = capsys.readouterr().out
    updated = (service_root / "src" / ".editorconfig").read_text(encoding="utf-8")
    assert updated.index("# END code-analysis") < updated.index(
        "dotnet_style_prefer_collection_expression"
    )
    assert (
        "PRESERVED existing .editorconfig content below managed region (3 lines)"
        in output
    )


def test_apply_level_switch_replaces_only_managed_content(
    apply_module, make_service, capsys
):
    # Arrange
    service_root = make_service(editorconfig=FORMS_EDITORCONFIG)
    apply_level(apply_module, service_root, "recommended")
    capsys.readouterr()

    # Act
    exit_code = apply_level(apply_module, service_root, "strict")

    # Assert
    output = capsys.readouterr().out
    assert exit_code == 0
    assert "LEVEL recommended -> strict" in output
    props = (service_root / "src" / "CodeAnalysis.props").read_text(
        encoding="utf-8"
    )
    editorconfig = (service_root / "src" / ".editorconfig").read_text(encoding="utf-8")
    assert "level=strict" in props
    assert "(level=strict)" in editorconfig
    assert "(level=recommended)" not in editorconfig
    assert "dotnet_style_prefer_collection_expression = never" in editorconfig
    # The shared import block is stable across level switches
    assert "UNCHANGED src/Directory.Build.props" in output


def test_apply_embeds_and_reports_the_team_baseline(apply_module, make_service, capsys):
    # Arrange
    service_root = make_service()

    # Act
    apply_level(apply_module, service_root, "recommended")

    # Assert
    output = capsys.readouterr().out
    editorconfig = (service_root / "src" / ".editorconfig").read_text(encoding="utf-8")
    assert "dotnet_diagnostic.CA1848.severity = none" in editorconfig
    assert "TEAM BASELINE" in output
    assert "CA1848" in output


def test_apply_reapplies_after_baseline_edit(
    apply_module, make_service, monkeypatch, capsys
):
    # Arrange — configured at recommended, then the team edits the shared template
    service_root = make_service()
    apply_level(apply_module, service_root, "recommended")
    monkeypatch.setattr(
        apply_module,
        "load_team_baseline_lines",
        lambda: ["[*.cs]", "dotnet_diagnostic.CA1707.severity = none"],
    )
    capsys.readouterr()

    # Act — same level, so this must not short-circuit as a no-op
    exit_code = apply_level(apply_module, service_root, "recommended")

    # Assert
    output = capsys.readouterr().out
    editorconfig = (service_root / "src" / ".editorconfig").read_text(encoding="utf-8")
    assert exit_code == 0
    assert "No changes" not in output
    assert "UPDATED src/.editorconfig" in output
    assert "dotnet_diagnostic.CA1707.severity = none" in editorconfig


def test_apply_dry_run_writes_nothing(apply_module, make_service, capsys):
    # Arrange
    service_root = make_service()

    # Act
    exit_code = apply_level(apply_module, service_root, "strict", dry_run=True)

    # Assert
    output = capsys.readouterr().out
    assert exit_code == 0
    assert "DRY RUN - no files were written" in output
    assert not (service_root / "src" / "CodeAnalysis.props").exists()
    assert not (service_root / "src" / "Directory.Build.props").exists()
    assert not (service_root / "src" / ".editorconfig").exists()


def test_apply_refuses_hand_edited_props_without_force(apply_module, make_service):
    # Arrange
    service_root = make_service()
    apply_level(apply_module, service_root, "minimum")
    props_path = service_root / "src" / "CodeAnalysis.props"
    edited = props_path.read_text(encoding="utf-8").replace("8.0-minimum", "latest")
    props_path.write_text(edited, encoding="utf-8", newline="")

    # Act / Assert
    with pytest.raises(AnalysisSetupError, match="hand-edited"):
        apply_level(apply_module, service_root, "recommended")


def test_apply_force_overwrites_hand_edited_props(apply_module, make_service, capsys):
    # Arrange
    service_root = make_service()
    apply_level(apply_module, service_root, "minimum")
    props_path = service_root / "src" / "CodeAnalysis.props"
    edited = props_path.read_text(encoding="utf-8").replace("8.0-minimum", "latest")
    props_path.write_text(edited, encoding="utf-8", newline="")
    capsys.readouterr()

    # Act
    exit_code = apply_level(apply_module, service_root, "recommended", force=True)

    # Assert
    output = capsys.readouterr().out
    assert exit_code == 0
    assert "WARNING: hand_edited_props" in output
    written = props_path.read_bytes().decode("utf-8")
    assert normalize_newlines(written) == normalize_newlines(
        render_codeanalysis_props("recommended")
    )


def test_apply_preserves_bom_and_crlf_in_shared_files(apply_module, make_service):
    # Arrange — a CRLF Directory.Build.props with a UTF-8 BOM
    service_root = make_service()
    dbp_path = service_root / "src" / "Directory.Build.props"
    dbp_path.write_bytes(b"\xef\xbb\xbf" + NU1507_PROPS.encode("utf-8"))

    # Act
    apply_level(apply_module, service_root, "minimum")

    # Assert
    raw = dbp_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" in raw
    assert b"NU1507" in raw
    # No bare-LF lines were introduced into the CRLF file
    assert b"\n" not in raw.replace(b"\r\n", b"")


def test_apply_flat_layout_writes_at_service_root(apply_module, make_service, capsys):
    # Arrange — DiracSpace.Services.DevOps shape
    service_root = make_service(flat=True)

    # Act
    apply_level(apply_module, service_root, "minimum")

    # Assert
    output = capsys.readouterr().out
    assert (service_root / "CodeAnalysis.props").exists()
    assert "Config root: ." in output
