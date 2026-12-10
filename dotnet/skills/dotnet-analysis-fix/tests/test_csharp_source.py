"""Unit tests for _csharp_source.py, the scanner every C# rewrite script depends on."""

import pytest
from csharp_source import Skip, code_mask, find_body, find_open_paren, header_start


def visible(text):
    """`text` with every non-code character shown as a dot (newlines kept)."""
    mask = code_mask(text)
    return "".join(c if mask[i] or c == "\n" else "." for i, c in enumerate(text))


def blanked(source, span):
    """`source` with `span` replaced by dots, newlines inside it kept."""
    return source.replace(span, "".join("\n" if c == "\n" else "." for c in span))


@pytest.mark.parametrize(
    "source, span",
    [
        ('a = "x{y}"; b = 1;', '"x{y}"'),
        ('a = "q\\"q"; b = 1;', '"q\\"q"'),
        ('a = @"x ""q"" y"; b = 1;', '@"x ""q"" y"'),
        ('a = """raw " "" """; b = 1;', '"""raw " "" """'),
        ("a = '\"'; b = 1;", "'\"'"),
        ("a = '\\''; b = 1;", "'\\''"),
        ("a = 1; // x { y\nb = 2;", "// x { y"),
        ("a = 1; /* x\n { */ b = 2;", "/* x\n { */"),
        ('a = $"{x} y"; b = 1;', '$"{x} y"'),
        ('a = $"{{lit}} {n:F2}"; b = 1;', '$"{{lit}} {n:F2}"'),
        ('d = $"{(f ? "x" : "y")} z"; e = 1;', '$"{(f ? "x" : "y")} z"'),
        ('e = $@"a {g("q")} ""b"""; h = 1;', '$@"a {g("q")} ""b"""'),
        ('a = "oops\nb = 2;', '"oops'),
    ],
)
def test_mask_blanks_comments_strings_and_character_literals(source, span):
    assert visible(source) == blanked(source, span)


def test_verbatim_identifiers_are_code():
    assert visible("@class = 2; @if = 3;") == "@class = 2; @if = 3;"


METHOD = (
    "class C\n{\n    public int Run(int a, string s = \"}\")\n    {\n"
    "        var t = \"{\";\n        return a;\n    }\n    int Next() => 1;\n}\n"
)


def test_body_ends_at_the_matching_brace_ignoring_braces_in_strings():
    mask = code_mask(METHOD)
    open_idx = METHOD.index("(")

    kind, start, end = find_body(METHOD, mask, open_idx)

    assert kind == "block"
    assert METHOD[start] == "{" and METHOD[end - 1] == "}"
    assert "Next" not in METHOD[start:end]


def test_expression_body_ends_at_its_semicolon():
    source = "class C\n{\n    int Twice(int n) => n * 2;\n    int Other() => 0;\n}\n"
    mask = code_mask(source)

    kind, _, end = find_body(source, mask, source.index("("))

    assert kind == "expression"
    assert source[:end].endswith("n * 2;")


@pytest.mark.parametrize("source", [
    "interface I\n{\n    void Run(int n);\n}\n",
    "abstract class C\n{\n    abstract void Run(int n);\n}\n",
])
def test_a_member_without_a_body_is_refused(source):
    with pytest.raises(Skip, match="no body"):
        find_body(source, code_mask(source), source.index("("))


def test_constructor_initializer_and_constraints_do_not_end_the_header():
    source = "class C : B\n{\n    public C(int n) : base(n)\n    {\n        Use(n);\n    }\n}\n"

    kind, start, end = find_body(source, code_mask(source), source.index("(n)"))

    assert kind == "block"
    assert "Use(n);" in source[start:end]


def test_open_paren_is_found_from_inside_the_parameter_list():
    source = "class C\n{\n    void Run(\n        int a,\n        Foo b = new(1))\n    {\n    }\n}\n"
    pos = source.index("Foo b")

    assert source[find_open_paren(source, code_mask(source), pos):][:5] == "(\n   "


def test_open_paren_is_not_found_outside_a_parameter_list():
    source = "class C\n{\n    int x;\n    int y = 1;\n}\n"

    assert find_open_paren(source, code_mask(source), source.index("y")) is None


def test_header_starts_after_the_previous_member():
    source = "class C\n{\n    int x;\n    /// <summary>s</summary>\n    public void Run() { }\n}\n"
    mask = code_mask(source)

    start = header_start(source, mask, source.index("Run(") + 3)

    assert source[start:].lstrip().startswith("/// <summary>")
