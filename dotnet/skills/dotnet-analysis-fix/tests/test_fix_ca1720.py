"""Unit tests for fix-ca1720.py — no real `dotnet` invocations.

The replacement name is the operator's decision, so what is tested is that the
sites are read correctly, that a rename covers exactly the parameter's scope, and
that every site the script refuses is refused.
"""

import pytest

CANNED_BUILD_OUTPUT = (
    r"C:\svc\src\A\Retry.cs(12,34): warning CA1720: Identifier 'intValue' contains type name "
    r"(https://learn.microsoft.com/dotnet/fundamentals/code-analysis/quality-rules/ca1720) "
    r"[C:\svc\src\A\A.csproj]" "\n"
    r"C:\svc\src\A\Retry.cs(12,34): warning CA1720: Identifier 'intValue' contains type name "
    r"(https://learn.microsoft.com/dotnet/fundamentals/code-analysis/quality-rules/ca1720) "
    r"[C:\svc\src\B\B.csproj]" "\n"
    r"C:\svc\src\A\Ids.cs(5,22): warning CA1720: Identifier 'guid' contains type name "
    r"(https://learn.microsoft.com/dotnet/fundamentals/code-analysis/quality-rules/ca1720) "
    r"[C:\svc\src\A\A.csproj]" "\n"
)

METHOD = """\
class Retry
{
    /// <summary>Waits.</summary>
    /// <param name="intValue">How many times.</param>
    /// <returns>Uses <paramref name="intValue"/>.</returns>
    public int Wait(int intValue, string label)
    {
        var message = "intValue is required";   // intValue in a comment
        return Compute(intValue: 3) + intValue + other.intValue;
    }
}
"""


def rename(module, source, line, col, old, new):
    """`col` is ignored: the first `old` on `line` is used, so the tests do not
    depend on hand-counted columns."""
    text_line = source.split("\n")[line - 1]
    found = text_line.index(old) + 1
    return module.rename_in_text(source, line, found, old, new)


def test_parses_identifier_and_dedupes(fix_ca1720_module):
    # Arrange / Act
    sites = fix_ca1720_module.parse_diagnostics(CANNED_BUILD_OUTPUT)

    # Assert
    by_name = {p.name: v for p, v in sites.items()}
    assert by_name["Retry.cs"] == [(12, 34, "intValue")]
    assert by_name["Ids.cs"] == [(5, 22, "guid")]


def test_rename_covers_the_whole_scope_and_leaves_text_alone(fix_ca1720_module):
    # Arrange — `Wait(int intValue` is on line 6; the name starts at column 21.
    line, col = 6, 1

    # Act
    result, doc_hits = rename(fix_ca1720_module, METHOD, line, col, "intValue", "retryCount")

    # Assert
    assert "int Wait(int retryCount, string label)" in result
    assert 'name="retryCount">How many' in result
    assert '<paramref name="retryCount"/>' in result
    assert doc_hits == 2
    assert "+ retryCount + other.intValue" in result  # a member access is not the parameter
    assert "Compute(intValue: 3)" in result  # a named argument names another method's parameter
    assert '"intValue is required"' in result  # string literal untouched
    assert "// intValue in a comment" in result  # comment untouched


def test_expression_bodied_member_is_renamed(fix_ca1720_module):
    source = "class C\n{\n    int Twice(int intValue) => intValue * 2;\n    int Other(int intValue) => 0;\n}\n"

    result, _ = rename(fix_ca1720_module, source, 3, 20, "intValue", "count")

    assert "Twice(int count) => count * 2;" in result
    assert "Other(int intValue)" in result  # the next member is a different scope


def test_multiline_parameter_list_is_renamed(fix_ca1720_module):
    source = (
        "class C\n{\n    void Run(\n        string name,\n        int intValue)\n"
        "    {\n        Use(intValue);\n    }\n}\n"
    )

    result, _ = rename(fix_ca1720_module, source, 5, 13, "intValue", "retries")

    assert "int retries)" in result
    assert "Use(retries);" in result


@pytest.mark.parametrize(
    "source, line, col, old, reason",
    [
        ("class C\n{\n    public int intValue { get; }\n}\n", 3, 16, "intValue", "member name"),
        ("class C\n{\n    public virtual void Run(int intValue) { }\n}\n", 3, 33, "intValue", "virtual"),
        ("class C\n{\n    public override void Run(int intValue) { }\n}\n", 3, 34, "intValue", "override"),
        ("interface I\n{\n    void Run(int intValue);\n}\n", 3, 18, "intValue", "no body"),
        ("record R(int intValue);\n", 1, 14, "intValue", "record"),
    ],
)
def test_unsafe_sites_are_refused(fix_ca1720_module, source, line, col, old, reason):
    with pytest.raises(fix_ca1720_module.Skip, match=reason):
        rename(fix_ca1720_module, source, line, col, old, "count")


def test_collision_with_an_existing_name_is_refused(fix_ca1720_module):
    source = "class C\n{\n    int Run(int intValue)\n    {\n        var count = 1;\n        return intValue + count;\n    }\n}\n"

    with pytest.raises(fix_ca1720_module.Skip, match="already appears"):
        rename(fix_ca1720_module, source, 3, 17, "intValue", "count")


def test_new_name_must_be_an_identifier(fix_ca1720_module):
    with pytest.raises(fix_ca1720_module.Skip, match="valid identifier"):
        rename(fix_ca1720_module, METHOD, 6, 21, "intValue", "retry count")
