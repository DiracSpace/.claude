"""Unit tests for fix-ca2201.py's pure parsing — no real `dotnet` invocations.

The replacement type is the operator's decision, so what is tested is that the
sites and their thrown types are read correctly, and that the doc comment above a
throw is found so the `<exception cref="…">` can move with it.
"""

CANNED_BUILD_OUTPUT = (
    r"C:\svc\src\A\StringExtensions.cs(85,19): warning CA2201: Exception type "
    r"System.NullReferenceException is reserved by the runtime "
    r"(https://aka.ms/ca2201) [C:\svc\src\A\A.csproj]" "\n"
    r"C:\svc\src\A\StringExtensions.cs(85,19): warning CA2201: Exception type "
    r"System.NullReferenceException is reserved by the runtime "
    r"(https://aka.ms/ca2201) [C:\svc\src\A\A.csproj]" "\n"
    r"C:\svc\src\A\Guards.cs(19,19): warning CA2201: Exception type System.Exception "
    r"is not sufficiently specific (https://aka.ms/ca2201) [C:\svc\src\A\A.csproj]" "\n"
)

DOCUMENTED_THROW = [
    "    /// <summary>Kebab-cases a string.</summary>",
    '    /// <exception cref="NullReferenceException">',
    "    /// Thrown when it is null.",
    "    /// </exception>",
    "    public static string ToKebab(string? str)",
    "    {",
    "        if (str is null)",
    "            throw new NullReferenceException(\"was null\");",
]


def test_parses_type_and_reason_and_dedupes(fix_ca2201_module):
    # Arrange / Act
    sites = fix_ca2201_module.parse_diagnostics(CANNED_BUILD_OUTPUT)

    # Assert — the short type name is what appears in source.
    by_name = {p.name: v for p, v in sites.items()}
    assert by_name["StringExtensions.cs"] == [
        (85, 19, "NullReferenceException", "is reserved by the runtime")
    ]
    assert by_name["Guards.cs"] == [(19, 19, "Exception", "is not sufficiently specific")]


def test_doc_block_above_the_throw_is_located(fix_ca2201_module):
    # Arrange / Act — the throw is on index 7; its member's doc block is 0..3.
    first, last = fix_ca2201_module.doc_block(DOCUMENTED_THROW, 7)

    # Assert
    assert (first, last) == (0, 3)


def test_no_doc_block_returns_nothing_rather_than_guessing(fix_ca2201_module):
    lines = [
        "    public static void Check(int n)",
        "    {",
        "        throw new Exception(\"x\");",
    ]
    assert fix_ca2201_module.doc_block(lines, 2) == (None, None)


def test_argument_exceptions_are_the_refused_set(fix_ca2201_module):
    # These take a parameter name first, so a bare type swap repurposes the message.
    assert fix_ca2201_module.PARAM_FIRST == {
        "ArgumentNullException", "ArgumentException", "ArgumentOutOfRangeException",
    }
