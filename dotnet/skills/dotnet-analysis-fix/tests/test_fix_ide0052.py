"""Unit tests for fix-ide0052.py's pure planning functions — no real `dotnet`
invocations.

Every other remediation script in this skill adds a token; this one deletes a
declaration and its assignments, so the interesting behaviour is what it REFUSES
to remove. That is what these tests pin down.
"""

CANNED_BUILD_OUTPUT = r"""MSBuild version 17.8.5+b5265ef37 for .NET
C:\svc\src\Fake.App\Handler.cs(9,52): warning IDE0052: Private member 'Handler._logger' can be removed as the value assigned to it is never read (https://aka.ms/ide0052) [C:\svc\src\Fake.App\Fake.App.csproj]
C:\svc\src\Fake.App\Handler.cs(9,52): warning IDE0052: Private member 'Handler._logger' can be removed as the value assigned to it is never read (https://aka.ms/ide0052) [C:\svc\src\Fake.App\Fake.App.csproj]
C:\svc\src\Fake.App\Handler.cs(11,28): warning IDE0052: Private member 'Handler._repo' can be removed as the value assigned to it is never read (https://aka.ms/ide0052) [C:\svc\src\Fake.App\Fake.App.csproj]
C:\svc\src\Fake.App\Thing.cs(13,20): warning IDE0052: Private property 'Thing.Prop' can be converted to a method as its get accessor is never invoked. [C:\svc\src\Fake.App\Fake.App.csproj]
C:\svc\src\Fake.App\Other.cs(4,10): warning IDE0044: Make field readonly [C:\svc\src\Fake.App\Fake.App.csproj]
"""


def plan(module, source, line_no, col, field):
    """Run plan_removal against a source snippet (1-based line_no)."""
    lines = source.split("\n")
    return module.plan_removal(
        lines, line_no, col, field, module.block_comment_lines(lines)
    )


def test_parse_diagnostics_dedupes_and_splits_out_the_property_form(fix_ide0052_module):
    # Arrange / Act
    sites, properties = fix_ide0052_module.parse_diagnostics(
        CANNED_BUILD_OUTPUT, fix_ide0052_module.Path(r"C:\svc\src\Fake.slnx")
    )

    # Assert — the duplicated _logger line collapses, IDE0044 is ignored, and the
    # property form is routed away from the removal path.
    assert [(p.name, v) for p, v in sites.items()] == [("Handler.cs", [(11, 28), (9, 52)])]
    assert len(properties) == 1
    assert properties[0][0] == "Fake.App/Thing.cs"


FIELD_AND_CTOR = """internal sealed class Handler
{
    private readonly ILogger<Handler> _logger;
    private readonly IRepo _repo;

    public Handler(ILogger<Handler> logger, IRepo repo)
    {
        _logger = logger;
        _repo = repo;
    }

    public int Run() => _repo.Count();
}"""


def test_removes_declaration_and_its_assignment(fix_ide0052_module):
    # Arrange / Act
    doomed, type_text, freed = plan(fix_ide0052_module, FIELD_AND_CTOR, 3, 39, "_logger")

    # Assert — the declaration (index 2) and the assignment (index 7).
    assert doomed == [2, 7]
    assert type_text == "ILogger<Handler>"
    assert freed == ["logger"]


def test_keeps_a_field_that_is_still_read(fix_ide0052_module):
    # Arrange / Act — _repo is read by Run(), so the analyzer would not report it;
    # if it ever did, removal must still be refused rather than break the build.
    doomed, reason, _ = plan(fix_ide0052_module, FIELD_AND_CTOR, 4, 28, "_repo")

    # Assert
    assert doomed is None
    assert "not a plain assignment" in reason


def test_reports_a_freed_parameter_only_when_nothing_else_uses_it(fix_ide0052_module):
    # Arrange
    source = FIELD_AND_CTOR.replace(
        "        _repo = repo;", "        _repo = repo;\n        Register(logger);"
    )
    lines = source.split("\n")

    # Act
    doomed, _, freed = plan(fix_ide0052_module, source, 3, 39, "_logger")

    # Assert — `logger` survives in Register(logger), so it is not reported freed.
    assert fix_ide0052_module.now_unused(lines, doomed, freed) == []


BLOCKED = {
    "multiple declarators on one line": "    private string _a, _b;",
    "attribute on the declaration line": "    [JsonInclude] private int _a;",
    "const field": "    private const string _a = \"x\";",
    "declaration does not end on the identifier's line": "    private readonly Func<int> _a =",
}


def test_blocked_declaration_shapes_are_skipped_with_a_reason(fix_ide0052_module):
    for expected, declaration in BLOCKED.items():
        # Arrange
        source = f"internal sealed class C\n{{\n{declaration}\n}}"
        col = declaration.index("_a") + 1

        # Act
        doomed, reason, _ = plan(fix_ide0052_module, source, 3, col, "_a")

        # Assert
        assert doomed is None, f"{declaration!r} should have been skipped"
        assert reason == expected


def test_generic_type_is_not_mistaken_for_a_second_declarator(fix_ide0052_module):
    # Arrange — the comma belongs to the type argument list, not to a declarator.
    source = (
        "internal sealed class C\n{\n"
        "    private readonly Dictionary<string, int> _map = [];\n}"
    )

    # Act
    doomed, type_text, _ = plan(fix_ide0052_module, source, 3, 46, "_map")

    # Assert
    assert doomed == [2]
    assert type_text == "Dictionary<string, int>"


def test_non_inert_assignment_blocks_removal(fix_ide0052_module):
    # Arrange — deleting this line would delete a guard clause.
    source = (
        "internal sealed class C\n{\n"
        "    private readonly string _a;\n\n"
        "    public C(string a)\n    {\n"
        "        _a = a ?? throw new ArgumentNullException(nameof(a));\n"
        "    }\n}"
    )

    # Act
    doomed, reason, _ = plan(fix_ide0052_module, source, 3, 29, "_a")

    # Assert
    assert doomed is None
    assert "non-inert" in reason


def test_partial_type_blocks_removal(fix_ide0052_module):
    # Arrange — another file of the same partial class may assign the field, and
    # this scan is file-local.
    source = "internal sealed partial class C\n{\n    private string _a;\n}"

    # Act
    doomed, reason, _ = plan(fix_ide0052_module, source, 3, 20, "_a")

    # Assert
    assert doomed is None
    assert reason == "enclosing type is partial"


def test_reference_from_commented_out_code_is_named_as_such(fix_ide0052_module):
    # Arrange — pending work that still names the dependency it will need.
    source = (
        "internal sealed class C\n{\n"
        "    private readonly IRepo _repo;\n\n"
        "    public C(IRepo repo)\n    {\n        _repo = repo;\n    }\n\n"
        "    public void Later()\n    {\n"
        "        /* TODO: finish this\n"
        "        var x = _repo.Get();*/\n"
        "    }\n}"
    )

    # Act
    doomed, reason, _ = plan(fix_ide0052_module, source, 3, 28, "_repo")

    # Assert
    assert doomed is None
    assert "commented-out code" in reason


def test_code_part_ignores_a_slash_inside_a_string(fix_ide0052_module):
    # Arrange / Act
    kept = fix_ide0052_module.code_part('    private string _u = "http://x"; // note')

    # Assert
    assert kept.strip() == 'private string _u = "http://x";'


def test_collapse_blanks_only_touches_a_deletion_boundary(fix_ide0052_module):
    # Arrange — index 1 is where a declaration was removed; the double blank at
    # index 4 is the author's and must survive.
    lines = ["{", "", "", "    public int N;", "", "", "}"]

    # Act
    kept = fix_ide0052_module.collapse_blanks(lines, {1, 2})

    # Assert
    assert kept == ["{", "", "    public int N;", "", "", "}"]
