"""Unit tests for fix-ca1859.py's pure planning functions — no real `dotnet`
invocations.

The edit is a type-token replacement driven entirely by the diagnostic text, so
the parts worth pinning down are the type-name arithmetic (the message uses
fully-qualified names, the source usually does not) and the guard that refuses to
touch a token the diagnostic was not talking about.
"""

CANNED_BUILD_OUTPUT = r"""MSBuild version 17.8.5+b5265ef37 for .NET
C:\svc\src\Fake.App\Handler.cs(5,33): warning CA1859: Change type of field '_field' from 'System.Collections.Generic.IList<int>' to 'System.Collections.Generic.List<int>' for improved performance (https://aka.ms/ca1859) [C:\svc\src\Fake.App\Fake.App.csproj]
C:\svc\src\Fake.App\Handler.cs(5,33): warning CA1859: Change type of field '_field' from 'System.Collections.Generic.IList<int>' to 'System.Collections.Generic.List<int>' for improved performance (https://aka.ms/ca1859) [C:\svc\src\Fake.App\Fake.App.csproj]
C:\svc\src\Fake.App\Handler.cs(9,20): warning CA1859: Change type of variable 'local' from 'System.Collections.Generic.IReadOnlyDictionary<System.Guid, System.Guid>' to 'System.Collections.Generic.Dictionary<System.Guid, System.Guid>' for improved performance (https://aka.ms/ca1859) [C:\svc\src\Fake.App\Fake.App.csproj]
C:\svc\src\Fake.App\Handler.cs(30,25): warning CA1859: Change return type of method 'Build' from 'System.Collections.Generic.IEnumerable<int>' to 'System.Collections.Generic.List<int>' for improved performance (https://aka.ms/ca1859) [C:\svc\src\Fake.App\Fake.App.csproj]
"""


def test_simplify_strips_namespaces_from_the_type_and_its_arguments(fix_ca1859_module):
    simplify = fix_ca1859_module.simplify
    assert simplify("System.Collections.Generic.IList<int>") == "IList<int>"
    assert (simplify("System.Collections.Generic.Dictionary<System.Guid, System.Guid>")
            == "Dictionary<Guid, Guid>")
    assert simplify("System.String") == "String"
    assert simplify("IList<int>") == "IList<int>"  # already short: unchanged


def test_namespaces_in_covers_generic_arguments(fix_ca1859_module):
    assert fix_ca1859_module.namespaces_in(
        "System.Collections.ObjectModel.Collection<System.Guid>"
    ) == {"System.Collections.ObjectModel", "System"}
    assert fix_ca1859_module.namespaces_in("List<int>") == set()


def test_parse_dedupes_and_routes_the_return_form_away_from_editing(fix_ca1859_module):
    # Arrange / Act
    sites, other = fix_ca1859_module.parse_diagnostics(
        CANNED_BUILD_OUTPUT, fix_ca1859_module.Path(r"C:\svc\src\Fake.slnx")
    )

    # Assert — field and variable are editable; the method-return form is listed
    # for a human because its edit shape is unverified.
    entries = next(iter(sites.values()))
    assert [(e[0], e[2]) for e in entries] == [(9, "local"), (5, "_field")]  # bottom-up
    assert [(o[2], o[3]) for o in other] == [("method return", "Build")]


def test_plan_edit_locates_the_type_token_after_the_modifiers(fix_ca1859_module):
    # Arrange — column 33 is the identifier, as the analyzer reports it.
    line = "    private readonly IList<int> _field = new List<int>();"
    col = line.index("_field") + 1

    # Act
    start, end, source = fix_ca1859_module.plan_edit(
        line, col, "System.Collections.Generic.IList<int>"
    )

    # Assert
    assert line[start:end] == "IList<int>"
    assert source == "IList<int>"


def test_plan_edit_refuses_a_token_the_diagnostic_did_not_name(fix_ca1859_module):
    # Arrange — the source holds a different type than the one reported, so the
    # line has moved since the build and the token must not be rewritten.
    line = "    private readonly ISet<int> _field = new HashSet<int>();"
    col = line.index("_field") + 1

    # Act
    start, _end, reason = fix_ca1859_module.plan_edit(
        line, col, "System.Collections.Generic.IList<int>"
    )

    # Assert
    assert start is None
    assert "not the same token" in reason


def test_plan_edit_refuses_a_wrapped_declaration(fix_ca1859_module):
    # Arrange — the type sits on the previous line, out of the analyzer's reach.
    line = "            wrapped = new List<int>();"
    col = line.index("wrapped") + 1

    # Act
    start, _end, reason = fix_ca1859_module.plan_edit(
        line, col, "System.Collections.Generic.IList<int>"
    )

    # Assert
    assert start is None
    assert reason == "type is not on the identifier's line"


def test_using_insert_index_prefers_the_last_using_then_the_namespace(fix_ca1859_module):
    idx = fix_ca1859_module.using_insert_index
    assert idx(["using A;", "using B;", "", "namespace N;"]) == 2
    assert idx(["namespace N;", "", "class C { }"]) == 0
    assert idx(["// header", "namespace N;"]) == 1
