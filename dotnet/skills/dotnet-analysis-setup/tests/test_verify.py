"""Unit tests for verify-analysis.py's pure parsing/formatting functions — no real
`dotnet` invocations."""

CANNED_BUILD_OUTPUT = r"""MSBuild version 17.8.5+b5265ef37 for .NET
  Determining projects to restore...
  Fake.Api -> C:\svc\src\Fake.Api\bin\Debug\net8.0\Fake.Api.dll
C:\svc\src\Fake.Api\Program.cs(10,13): warning CA1822: Member 'Run' does not access instance data [C:\svc\src\Fake.Api\Fake.Api.csproj]
C:\svc\src\Fake.Api\Program.cs(10,13): warning CA1822: Member 'Run' does not access instance data [C:\svc\src\Fake.Core\Fake.Core.csproj]
C:\svc\src\Fake.Api\Service.cs(22,9): warning IDE0005: Using directive is unnecessary. [C:\svc\src\Fake.Api\Fake.Api.csproj]
C:\svc\src\Fake.Api\Service.cs(30,5): warning CA1822: Member 'Go' does not access instance data [C:\svc\src\Fake.Api\Fake.Api.csproj]
C:\svc\src\Fake.Core\Thing.cs(5,10): error CS8618: Non-nullable property 'Name' must contain a non-null value [C:\svc\src\Fake.Core\Fake.Core.csproj]
C:\svc\src\Fake.Core\Fake.Core.csproj : warning NU1903: Package 'Old.Package' 1.0.0 has a known high severity vulnerability
    0 Warning(s) is not a diagnostic line
Build FAILED.
"""


def test_parse_diagnostics_groups_and_dedupes(verify_module):
    # Arrange / Act
    groups = verify_module.parse_build_diagnostics(CANNED_BUILD_OUTPUT)

    # Assert — the repeated CA1822 at Program.cs(10,13) counts once
    by_id = {group["id"]: group for group in groups}
    assert by_id["CA1822"]["count"] == 2
    assert by_id["CA1822"]["severity"] == "warning"
    assert by_id["IDE0005"]["count"] == 1
    assert by_id["CS8618"]["severity"] == "error"
    assert by_id["NU1903"]["count"] == 1
    assert set(by_id) == {"CA1822", "IDE0005", "CS8618", "NU1903"}


def test_parse_diagnostics_sorts_by_count_then_id(verify_module):
    # Arrange / Act
    groups = verify_module.parse_build_diagnostics(CANNED_BUILD_OUTPUT)

    # Assert
    assert groups[0]["id"] == "CA1822"
    assert [group["id"] for group in groups[1:]] == ["CS8618", "IDE0005", "NU1903"]


def test_parse_diagnostics_captures_example_location(verify_module):
    # Arrange / Act
    groups = verify_module.parse_build_diagnostics(CANNED_BUILD_OUTPUT)

    # Assert
    ca1822 = next(group for group in groups if group["id"] == "CA1822")
    assert ca1822["example_location"] == r"C:\svc\src\Fake.Api\Program.cs(10,13)"


def test_summary_top_limits_output(verify_module):
    # Arrange
    groups = verify_module.parse_build_diagnostics(CANNED_BUILD_OUTPUT)

    # Act
    lines = verify_module.format_diagnostic_summary(groups, top=2)

    # Assert
    diag_lines = [line for line in lines if line.startswith("DIAG ")]
    assert len(diag_lines) == 2
    assert "... 2 more rule(s) beyond --summary-top 2" in lines
    assert lines[-1] == "Distinct rules: 4, total diagnostics: 5"


def test_summary_without_truncation(verify_module):
    # Arrange
    groups = verify_module.parse_build_diagnostics(CANNED_BUILD_OUTPUT)

    # Act
    lines = verify_module.format_diagnostic_summary(groups, top=20)

    # Assert
    assert len([line for line in lines if line.startswith("DIAG ")]) == 4
    assert not any("more rule(s)" in line for line in lines)


def test_parse_diagnostics_empty_output(verify_module):
    # Arrange / Act
    groups = verify_module.parse_build_diagnostics(
        "Build succeeded.\n    0 Warning(s)\n"
    )
    lines = verify_module.format_diagnostic_summary(groups, top=20)

    # Assert
    assert groups == []
    assert lines == ["Distinct rules: 0, total diagnostics: 0"]


def test_pick_solution_prefers_config_root(verify_module, make_service):
    # Arrange
    service_root = make_service()
    nested = service_root / "src" / "Nested.Web" / "Nested.Web.sln"
    nested.parent.mkdir(parents=True, exist_ok=True)
    nested.write_text("", encoding="utf-8")

    # Act
    solution = verify_module.pick_solution(service_root)

    # Assert
    assert solution.parent == service_root / "src"
