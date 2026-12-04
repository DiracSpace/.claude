"""Unit tests for fix-ca2016.py's pure parsing/reporting functions — no real
`dotnet` or `git` invocations.

The rule has an official fixer, but the CLI does not surface the diagnostic on a
real project, so the edit is done in-script: these tests cover reading sites out of
build output and the argument append itself, shape by shape.
"""

CANNED_BUILD_OUTPUT = r"""MSBuild version 17.8.5+b5265ef37 for .NET
C:\svc\src\Fake.App\CreateFormCommand.cs(49,15): warning CA2016: Forward the 'cancellationToken' parameter to the 'ProcessAsync' method or pass in 'CancellationToken.None' explicitly to indicate intentionally not propagating the token (https://aka.ms/ca2016) [C:\svc\src\Fake.App\Fake.App.csproj]
C:\svc\src\Fake.App\CreateFormCommand.cs(49,15): warning CA2016: Forward the 'cancellationToken' parameter to the 'ProcessAsync' method or pass in 'CancellationToken.None' explicitly to indicate intentionally not propagating the token (https://aka.ms/ca2016) [C:\svc\src\Fake.App\Fake.App.csproj]
C:\svc\src\Fake.App\DeleteFormCommand.cs(44,19): warning CA2016: Forward the 'ct' parameter to the 'SaveAsync' method or pass in 'CancellationToken.None' explicitly to indicate intentionally not propagating the token (https://aka.ms/ca2016) [C:\svc\src\Fake.App\Fake.App.csproj]
C:\svc\src\Fake.Tests\ThingTests.cs(10,9): warning CA2016: Forward the 'cancellationToken' parameter to the 'RunAsync' method or pass in 'CancellationToken.None' explicitly to indicate intentionally not propagating the token (https://aka.ms/ca2016) [C:\svc\src\Fake.Tests\Fake.Tests.csproj]
C:\svc\src\Fake.App\Other.cs(4,10): warning CA1305: Specify IFormatProvider [C:\svc\src\Fake.App\Fake.App.csproj]
"""

FAILED_BUILD_OUTPUT = r"""C:\svc\src\Fake.App\Thing.cs(5,10): error CS0246: The type or namespace name 'IRepo' could not be found [C:\svc\src\Fake.App\Fake.App.csproj]
Build FAILED.
"""


def test_parses_sites_with_parameter_and_target_method(fix_ca2016_module):
    # Arrange / Act
    sites = fix_ca2016_module.parse_diagnostics(CANNED_BUILD_OUTPUT)

    # Assert — duplicate build lines collapse, CA1305 is ignored, and the
    # parameter/method names come through for the report.
    by_name = {p.name: v for p, v in sites.items()}
    assert sorted(by_name) == ["CreateFormCommand.cs", "DeleteFormCommand.cs", "ThingTests.cs"]
    assert by_name["CreateFormCommand.cs"] == [(49, 15, "cancellationToken", "ProcessAsync")]
    assert by_name["DeleteFormCommand.cs"] == [(44, 19, "ct", "SaveAsync")]


def test_a_failed_build_yields_no_sites_rather_than_a_false_all_clear(fix_ca2016_module):
    # Arrange / Act — main() checks the exit code before trusting this, because a
    # failed build parses as zero diagnostics.
    assert fix_ca2016_module.parse_diagnostics(FAILED_BUILD_OUTPUT) == {}
    assert fix_ca2016_module.ERROR.search(FAILED_BUILD_OUTPUT) is not None


def test_error_regex_reads_location_and_message(fix_ca2016_module):
    # Arrange / Act
    m = fix_ca2016_module.ERROR.search(FAILED_BUILD_OUTPUT)

    # Assert
    assert m.group("loc").endswith("Thing.cs(5,10)")
    assert m.group("msg").startswith("error CS0246:")


def forward(fix_ca2016_module, source, entries):
    """Run the insertion pass over `source`; entries are (line, col, param, method)."""
    return fix_ca2016_module.forward_pass(source, entries, "Fake.cs")


def test_appends_the_token_as_the_last_argument(fix_ca2016_module):
    # Arrange
    src = "class C {\n    void M() {\n        Go(1);\n    }\n}\n"

    # Act
    text, applied, notes = forward(fix_ca2016_module, src, [(3, 9, "cancellationToken", "Go")])

    # Assert
    assert "Go(1, cancellationToken);" in text
    assert [a[1:] for a in applied] == [("cancellationToken", "Go")]
    assert notes == []


def test_an_empty_argument_list_takes_the_token_alone(fix_ca2016_module):
    # Arrange
    src = "class C {\n    void M() {\n        Go();\n    }\n}\n"

    # Act
    text, applied, _ = forward(fix_ca2016_module, src, [(3, 9, "ct", "Go")])

    # Assert — no leading comma, or it would not compile.
    assert "Go(ct);" in text
    assert len(applied) == 1


def test_a_multiline_call_keeps_its_closing_paren_on_its_own_line(fix_ca2016_module):
    # Arrange
    src = 'class C {\n    void M() {\n        Go(\n            "a",\n            2\n        );\n    }\n}\n'

    # Act
    text, applied, _ = forward(fix_ca2016_module, src, [(3, 9, "token", "Go")])

    # Assert — the token follows the last argument, not the paren.
    assert "            2, token\n        );" in text
    assert len(applied) == 1


def test_a_named_argument_is_skipped_because_a_positional_append_would_not_compile(
    fix_ca2016_module,
):
    # Arrange
    src = "class C {\n    void M() {\n        Go(value: 1);\n    }\n}\n"

    # Act
    text, applied, notes = forward(fix_ca2016_module, src, [(3, 9, "ct", "Go")])

    # Assert — unchanged, and the reason is reported rather than swallowed.
    assert text == src
    assert applied == []
    assert "named argument" in notes[0]


def test_a_comment_in_the_argument_list_is_skipped(fix_ca2016_module):
    # Arrange — the insertion point would land inside the comment.
    src = "class C {\n    void M() {\n        Go(1 // why\n        );\n    }\n}\n"

    # Act
    text, applied, notes = forward(fix_ca2016_module, src, [(3, 9, "ct", "Go")])

    # Assert
    assert text == src
    assert applied == []
    assert "comment" in notes[0]


def test_a_double_slash_inside_a_string_is_not_a_comment(fix_ca2016_module):
    # Arrange
    src = 'class C {\n    void M() {\n        Go("https://x/a//b");\n    }\n}\n'

    # Act
    text, applied, notes = forward(fix_ca2016_module, src, [(3, 9, "ct", "Go")])

    # Assert
    assert 'Go("https://x/a//b", ct);' in text
    assert len(applied) == 1 and notes == []


def test_a_nested_generic_call_is_matched(fix_ca2016_module):
    # Arrange
    src = 'class C {\n    void M() {\n        Go<List<int>>("g");\n    }\n}\n'

    # Act
    text, applied, _ = forward(fix_ca2016_module, src, [(3, 9, "ct", "Go")])

    # Assert
    assert 'Go<List<int>>("g", ct);' in text
    assert len(applied) == 1


def test_multiple_sites_in_one_file_all_land_correctly(fix_ca2016_module):
    # Arrange — the pass walks bottom-up so the earlier site's offset stays valid.
    src = "class C {\n    void M() {\n        A(1);\n        B(2);\n    }\n}\n"

    # Act
    text, applied, _ = forward(
        fix_ca2016_module, src, [(3, 9, "ct", "A"), (4, 9, "ct", "B")]
    )

    # Assert
    assert "A(1, ct);" in text and "B(2, ct);" in text
    assert len(applied) == 2


def test_a_call_missing_at_the_reported_column_is_skipped_not_guessed_at(fix_ca2016_module):
    # Arrange — the diagnostic names a method that is not there.
    src = "class C {\n    void M() {\n        Go(1);\n    }\n}\n"

    # Act
    text, applied, notes = forward(fix_ca2016_module, src, [(3, 9, "ct", "Missing")])

    # Assert
    assert text == src
    assert applied == []
    assert "not found at reported column" in notes[0]
