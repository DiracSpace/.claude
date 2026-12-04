"""Unit tests for fix-ca1051.py's pure planning functions — no real `dotnet`
invocations.

The conversion is a same-line rewrite, so the tests pin down the accessor choice
(a `readonly` field must not become settable), the initializer that runs past the
line, and the shapes that must be refused.
"""

import re


def plan(module, line, name):
    """Call plan_property at the identifier's column, as the compiler reports it.

    Whole-word, because a field name can also be a suffix of its own type
    (`JsonSerializerOptions Options`)."""
    return module.plan_property(line, re.search(rf"\b{name}\b", line).start() + 1, name)


def test_mutable_field_becomes_a_settable_property(fix_ca1051_module):
    new_line, accessors, type_text = plan(
        fix_ca1051_module, "    public int Count;", "Count"
    )
    assert new_line == "    public int Count { get; set; }"
    assert accessors == "{ get; set; }"
    assert type_text == "int"


def test_readonly_field_becomes_get_only_and_keeps_its_initializer(fix_ca1051_module):
    # Arrange — the initializer continues on the following lines, which the
    # same-line edit must leave completely alone.
    line = "    public readonly JsonSerializerOptions Options = new()"

    # Act
    new_line, accessors, _ = plan(fix_ca1051_module, line, "Options")

    # Assert
    assert new_line == "    public JsonSerializerOptions Options { get; } = new()"
    assert accessors == "{ get; }"


def test_generic_type_survives_the_declarator_check(fix_ca1051_module):
    # Arrange — the comma belongs to the type arguments, not to a second field.
    line = "    public Dictionary<string, int> Map = [];"

    # Act
    new_line, _accessors, type_text = plan(fix_ca1051_module, line, "Map")

    # Assert
    assert new_line == "    public Dictionary<string, int> Map { get; set; } = [];"
    assert type_text == "Dictionary<string, int>"


REFUSED = {
    "    public volatile int Flag;": "volatile field has no property equivalent",
    "    [JsonInclude] public int N;": "attribute on the declaration line",
    "    public static int Shared;": "static field -- CA1051 targets instance fields; left alone",
}


def test_refused_shapes_report_a_reason(fix_ca1051_module):
    for line, expected in REFUSED.items():
        name = line.rstrip(";").split()[-1]
        new_line, reason, _ = plan(fix_ca1051_module, line, name)
        assert new_line is None, f"{line!r} should have been refused"
        assert reason == expected


def test_both_declarators_of_one_line_are_refused(fix_ca1051_module):
    # Arrange — CA1051 reports A and B separately; for B the prefix reads `int A,`,
    # so the comma has to be caught on either side of the identifier.
    line = "    public int A, B;"

    # Act
    for name in ("A", "B"):
        new_line, reason, _ = plan(fix_ca1051_module, line, name)

        # Assert
        assert new_line is None
        assert reason == "multiple declarators on one line"


def test_enclosing_type_reports_struct_so_layout_risk_can_be_skipped(fix_ca1051_module):
    lines = [
        "namespace P;",
        "",
        "public struct Holder",
        "{",
        "    public int Field;",
        "}",
    ]
    assert fix_ca1051_module.enclosing_type(lines, 4) == ("struct", "Holder")


def test_parse_diagnostics_dedupes_and_sorts_bottom_up(fix_ca1051_module):
    output = (
        r"C:\svc\src\A\Fixture.cs(8,16): warning CA1051: Do not declare visible instance fields "
        r"[C:\svc\src\A\A.csproj]" "\n"
        r"C:\svc\src\A\Fixture.cs(8,16): warning CA1051: Do not declare visible instance fields "
        r"[C:\svc\src\A\A.csproj]" "\n"
        r"C:\svc\src\A\Fixture.cs(20,16): warning CA1051: Do not declare visible instance fields "
        r"[C:\svc\src\A\A.csproj]" "\n"
    )
    sites = fix_ca1051_module.parse_diagnostics(output)
    assert list(sites.values()) == [[(20, 16), (8, 16)]]


def test_underscore_prefixed_field_is_skipped_not_made_public(fix_ca1051_module):
    new_line, reason, _ = plan(
        fix_ca1051_module, "    public readonly List<Tier> _tiers;", "_tiers"
    )
    assert new_line is None
    assert "underscore" in reason


def test_outside_references_find_code_and_string_uses(fix_ca1051_module, tmp_path):
    # Arrange
    declaring = tmp_path / "Connection.cs"
    declaring.write_text("public List<Tier> Tiers;")
    (tmp_path / "Mapper.cs").write_text("c.Tiers.Add(t); typeof(C).GetField(\"Tiers\");")
    (tmp_path / "obj").mkdir()
    (tmp_path / "obj" / "Gen.cs").write_text("Tiers")

    # Act
    files, reflective = fix_ca1051_module.find_outside_references(
        tmp_path, declaring.resolve(), "Tiers"
    )

    # Assert
    assert [f.name for f in files] == ["Mapper.cs"]
    assert reflective == 1


def test_no_outside_references_reports_nothing(fix_ca1051_module, tmp_path):
    declaring = tmp_path / "A.cs"
    declaring.write_text("public int Count;")
    assert fix_ca1051_module.find_outside_references(
        tmp_path, declaring.resolve(), "Count"
    ) == ([], 0)
