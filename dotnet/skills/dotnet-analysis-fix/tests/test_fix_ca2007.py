"""Unit tests for fix-ca2007.py's pure parsing and rewriting — no `dotnet` calls."""

import pytest

CANNED_BUILD_OUTPUT = (
    r"C:\svc\src\A\Repo.cs(41,19): warning CA2007: Consider calling ConfigureAwait on the "
    r"awaited task (https://learn.microsoft.com/dotnet/fundamentals/code-analysis/quality-rules/ca2007) "
    r"[C:\svc\src\A\A.csproj]" "\n"
    r"C:\svc\src\A\Repo.cs(41,19): warning CA2007: Consider calling ConfigureAwait on the "
    r"awaited task (https://aka.ms/ca2007) [C:\svc\src\B\B.csproj]" "\n"
)


def edit(module, source, line, needle="await"):
    """Edit the first `needle` on `line` (1-based)."""
    col = source.split("\n")[line - 1].index(needle) + 1
    return module.add_configure_await(source, line, col)


def test_parses_sites_and_dedupes(fix_ca2007_module):
    sites = fix_ca2007_module.parse_diagnostics(CANNED_BUILD_OUTPUT)

    assert {p.name: v for p, v in sites.items()} == {"Repo.cs": [(41, 19)]}


@pytest.mark.parametrize(
    "line, expected",
    [
        ("var x = await repo.GetAsync(id, ct);", "var x = await repo.GetAsync(id, ct).ConfigureAwait(false);"),
        ("await Task.Delay(10);", "await Task.Delay(10).ConfigureAwait(false);"),
        ("return (await Load()).Items;", "return (await Load().ConfigureAwait(false)).Items;"),
        ("await a?.RunAsync();", "await a?.RunAsync().ConfigureAwait(false);"),
        ("await client\n            .Send(msg)\n            .Ok();",
         "await client\n            .Send(msg)\n            .Ok().ConfigureAwait(false);"),
        ("var x = await Get<Dictionary<int, string>>(1);",
         "var x = await Get<Dictionary<int, string>>(1).ConfigureAwait(false);"),
        ("Use(await Get<int>(1), 2);", "Use(await Get<int>(1).ConfigureAwait(false), 2);"),
    ],
)
def test_adds_configure_await_to_the_awaited_expression(fix_ca2007_module, line, expected):
    source = f"class C\n{{\n    async Task M()\n    {{\n        {line}\n    }}\n}}\n"

    result = edit(fix_ca2007_module, source, 5)

    assert f"        {expected}" in result


def test_string_containing_await_is_not_touched(fix_ca2007_module):
    source = 'class C\n{\n    async Task M()\n    {\n        Log("await x;"); await Go();\n    }\n}\n'
    col = source.split("\n")[4].index("; await") + 3  # the real await

    result = fix_ca2007_module.add_configure_await(source, 5, col)

    assert 'Log("await x;"); await Go().ConfigureAwait(false);' in result


@pytest.mark.parametrize(
    "line, reason",
    [
        ("await foreach (var x in source) { }", "foreach"),
        ("await using var s = Open();", "using"),
        ("await Task.Yield();", "YieldAwaitable"),
        ("var x = await a ?? b;", "larger expression"),
        ("var x = await a + 1;", "larger expression"),
        ("var x = await a > b;", "larger expression"),
        ("var x = await Foo() is null;", "larger expression"),
        ("var x = await Foo() as Bar;", "larger expression"),
        ("await Go().ConfigureAwait(false);", "already"),
    ],
)
def test_unsafe_sites_are_skipped(fix_ca2007_module, line, reason):
    source = f"class C\n{{\n    async Task M()\n    {{\n        {line}\n    }}\n}}\n"

    with pytest.raises(fix_ca2007_module.Skip, match=reason):
        edit(fix_ca2007_module, source, 5)


def test_nested_awaits_are_each_edited_inner_first(fix_ca2007_module):
    source = "\n".join([
        "class C", "{", "    async Task M()", "    {",
        "        Use(await F(await G()), 2);",
        "    }", "}", "",
    ])
    line = source.split("\n")[4]
    inner, outer = line.rindex("await") + 1, line.index("await") + 1

    # Bottom-up, as the script applies them: the later column first.
    source = fix_ca2007_module.add_configure_await(source, 5, inner)
    result = fix_ca2007_module.add_configure_await(source, 5, outer)

    assert "Use(await F(await G().ConfigureAwait(false)).ConfigureAwait(false), 2);" in result
