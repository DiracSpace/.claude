"""Unit tests for fix-cs1998.py — no real `dotnet` invocations.

The rewrite drops `async` and returns the finished task by hand, so what is tested
is the exact text produced for Task and Task<T>, and every site that is refused.
"""

import pytest

CANNED_BUILD_OUTPUT = (
    r"C:\svc\src\A\Svc.cs(30,28): warning CS1998: This async method lacks 'await' operators "
    r"and will run synchronously. Consider using the 'await' operator to await non-blocking "
    r"API calls [C:\svc\src\A\A.csproj]" "\n"
    r"C:\svc\src\A\Svc.cs(30,28): warning CS1998: This async method lacks 'await' operators "
    r"and will run synchronously. [C:\svc\src\B\B.csproj]" "\n"
)


def rewrite(module, source, name):
    """Rewrite the method called `name`: the diagnostic is reported at its name."""
    for number, text in enumerate(source.split("\n"), 1):
        if f" {name}(" in text or f" {name}<" in text:
            return module.remove_async(source, number, text.index(name) + 1)
    raise AssertionError(f"no method {name}")


def wrap(body, signature="public async Task Run()"):
    return f"class C\n{{\n    {signature}\n    {{\n{body}    }}\n}}\n"


def test_parses_sites_and_dedupes(fix_cs1998_module):
    sites = fix_cs1998_module.parse_diagnostics(CANNED_BUILD_OUTPUT)

    assert {p.name: v for p, v in sites.items()} == {"Svc.cs": [(30, 28)]}


def test_task_method_gets_a_completed_task_appended(fix_cs1998_module):
    source = wrap("        Work();\n")

    result = rewrite(fix_cs1998_module, source, "Run")

    assert result == wrap("        Work();\n        return Task.CompletedTask;\n", "public Task Run()")


def test_bare_returns_in_a_task_method_become_completed_tasks(fix_cs1998_module):
    source = wrap("        if (x) return;\n        Work();\n")

    result = rewrite(fix_cs1998_module, source, "Run")

    assert "if (x) return Task.CompletedTask;" in result
    assert "        Work();\n        return Task.CompletedTask;\n" in result


def test_task_of_t_wraps_every_return_with_an_explicit_type(fix_cs1998_module):
    source = wrap("        if (x) return null;\n        return Make(1, 2);\n",
                  "public async Task<string?> Get()")

    result = rewrite(fix_cs1998_module, source, "Get")

    assert "public Task<string?> Get()" in result
    assert "return Task.FromResult<string?>(null);" in result
    assert "return Task.FromResult<string?>(Make(1, 2));" in result


def test_final_return_or_throw_gets_nothing_appended(fix_cs1998_module):
    source = wrap('        throw new NotImplementedException();\n')

    result = rewrite(fix_cs1998_module, source, "Run")

    assert "Task.CompletedTask" not in result
    assert "public Task Run()" in result


def test_other_modifiers_and_attributes_survive(fix_cs1998_module):
    source = wrap("        Work();\n", "[Obsolete] public override async Task Run()")

    result = rewrite(fix_cs1998_module, source, "Run")

    assert "[Obsolete] public override Task Run()" in result


def test_one_line_body_is_handled(fix_cs1998_module):
    source = "class C\n{\n    async Task Run() { Work(); }\n}\n"

    result = rewrite(fix_cs1998_module, source, "Run")

    assert "    Task Run() { Work(); return Task.CompletedTask; }" in result


def test_crlf_line_endings_are_kept(fix_cs1998_module):
    source = wrap("        Work();\n").replace("\n", "\r\n")

    result = rewrite(fix_cs1998_module, source, "Run")

    assert "\r\n        return Task.CompletedTask;\r\n" in result
    assert "\n" not in result.replace("\r\n", "")


@pytest.mark.parametrize(
    "source, reason",
    [
        ("class C\n{\n    async Task Run() => Work();\n}\n", "expression-bodied"),
        (wrap("        Work();\n", "public async void Run()"), "not Task"),
        (wrap("        Work();\n", "public async ValueTask Run()"), "ValueTask"),
        (wrap("        items.ForEach(x => Use(x));\n"), "lambda"),
        (wrap("        Task.Run(delegate { });\n"), "anonymous method"),
        (wrap("        using var s = Open();\n"), "using"),
        (wrap("        int Local(int n)\n        {\n            return n;\n        }\n"), "local function"),
    ],
)
def test_unsafe_sites_are_skipped(fix_cs1998_module, source, reason):
    with pytest.raises(fix_cs1998_module.Skip, match=reason):
        rewrite(fix_cs1998_module, source, "Run")


def test_control_flow_blocks_are_not_mistaken_for_local_functions(fix_cs1998_module):
    source = wrap("        foreach (var x in xs)\n        {\n            Use(x);\n        }\n"
                  "        if (a)\n        {\n            Go();\n        }\n"
                  "        try\n        {\n            Go();\n        }\n"
                  "        catch (Exception e) when (e is IOException)\n        {\n            Go();\n        }\n")

    result = rewrite(fix_cs1998_module, source, "Run")

    assert "public Task Run()" in result


def test_scan_finds_async_methods_without_await(fix_cs1998_module):
    source = (
        "class C\n{\n"
        "    public async Task A() { Work(); }\n"
        "    private static async Task<int> B(int x)\n    {\n        return x;\n    }\n"
        "    public async Task C2() { await Task.Delay(1); }\n"
        "    public async Task<bool> D<T>(T item) => true;\n"
        "}\n"
    )

    sites = fix_cs1998_module.scan_sites(source)

    assert sorted(line for line, _ in sites) == [3, 4, 9]


def test_scan_ignores_lambdas_and_the_text_inside_strings_and_comments(fix_cs1998_module):
    source = (
        "class C\n{\n"
        "    void M() { Run(async () => { Work(); }); Run(async x => Work()); }\n"
        "    public async Task A()\n    {\n        // await later\n        var s = \"await\";\n"
        "        await Task.Yield();\n    }\n"
        "}\n"
    )

    assert fix_cs1998_module.scan_sites(source) == []


def test_a_scanned_site_is_rewritten_like_a_reported_one(fix_cs1998_module):
    source = wrap("        Work();\n")
    (line, col), = fix_cs1998_module.scan_sites(source)

    result = fix_cs1998_module.remove_async(source, line, col)

    assert "async" not in result
    assert "return Task.CompletedTask;" in result
