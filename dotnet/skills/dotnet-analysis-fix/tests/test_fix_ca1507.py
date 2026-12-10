"""Unit tests for fix-ca1507.py's pure parsing and rewriting — no `dotnet` calls."""

CANNED_BUILD_OUTPUT = (
    r"C:\svc\src\Core\SettingType.cs(443,66): warning CA1507: Use nameof in place of string "
    r"literal 'Schema' (https://learn.microsoft.com/dotnet/fundamentals/code-analysis/quality-rules/ca1507) "
    r"[C:\svc\src\Core\Core.csproj]" "\n"
    r"C:\svc\src\Core\SettingType.cs(443,66): warning CA1507: Use nameof in place of string "
    r"literal 'Schema' (https://aka.ms/ca1507) [C:\svc\src\Other\Other.csproj]" "\n"
    r"C:\svc\src\Core\SettingType.cs(447,66): warning CA1507: Use nameof in place of string "
    r"literal 'Schema' (https://aka.ms/ca1507) [C:\svc\src\Core\Core.csproj]" "\n"
)


def test_parses_sites_dedupes_and_orders_bottom_up(fix_ca1507_module):
    sites = fix_ca1507_module.parse_diagnostics(CANNED_BUILD_OUTPUT)

    assert {p.name: v for p, v in sites.items()} == {
        "SettingType.cs": [(447, 66, "Schema"), (443, 66, "Schema")]
    }


def test_replaces_the_literal_at_the_reported_column(fix_ca1507_module):
    source = 'throw new ValidationException([new ValidationFailure("Schema", ex.Message)]);'
    col = source.index('"Schema"') + 1

    result = fix_ca1507_module.replace_literal(source, 1, col, "Schema")

    assert result == "throw new ValidationException([new ValidationFailure(nameof(Schema), ex.Message)]);"


def test_replaces_on_a_later_line_of_a_crlf_file(fix_ca1507_module):
    source = 'var a = 1;\r\nvar b = Check("Name");\r\n'
    col = source.split("\r\n")[1].index('"Name"') + 1

    result = fix_ca1507_module.replace_literal(source, 2, col, "Name")

    assert result == 'var a = 1;\r\nvar b = Check(nameof(Name));\r\n'


def test_fix_file_replaces_every_site_bottom_up(fix_ca1507_module):
    source = 'A("Schema");\nB("Schema", $"x");\n'
    entries = [(2, 3, "Schema"), (1, 3, "Schema")]

    text, replaced, notes = fix_ca1507_module.fix_file(source, entries, "F.cs")

    assert text == 'A(nameof(Schema));\nB(nameof(Schema), $"x");\n'
    assert (replaced, notes) == (2, [])


def test_refuses_a_verbatim_literal(fix_ca1507_module):
    source = 'Check(@"Schema");'
    col = source.index('"Schema"') + 1

    assert fix_ca1507_module.replace_literal(source, 1, col, "Schema") is None


def test_refuses_when_the_source_does_not_match_the_diagnostic(fix_ca1507_module):
    source = 'Check("Other");'
    col = source.index('"Other"') + 1

    assert fix_ca1507_module.replace_literal(source, 1, col, "Schema") is None


def test_skipped_site_is_reported_and_leaves_the_text_alone(fix_ca1507_module):
    source = 'Check(@"Schema");'
    col = source.index('"Schema"') + 1

    text, replaced, notes = fix_ca1507_module.fix_file(source, [(1, col, "Schema")], "F.cs")

    assert text == source
    assert replaced == 0
    assert len(notes) == 1 and "F.cs:1" in notes[0]
