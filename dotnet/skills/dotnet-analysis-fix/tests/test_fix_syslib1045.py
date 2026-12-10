r"""Unit tests for fix-syslib1045.py's pure helpers — no real `dotnet` or `git`
invocations.

The transformation is Roslyn's. What this script contributes is the loop that knows
when the fixer has stopped making progress (it converts one site per file per pass)
and a candidate scan for the dry run, since the rule cannot be enumerated any other
way.
"""

SOURCE = '''using System.Text.RegularExpressions;

namespace P;

public static class StringExtensions
{
    private static readonly Regex _kebab = new(@"([a-z0-9])([A-Z])", RegexOptions.Compiled);
    private static readonly Regex _sep = new Regex(@"[\\s_]+");

    public static bool IsDigits(string s) => Regex.IsMatch(s, @"^\\d+$");
    public static string Pretty(string s) => s.Trim();

    [GeneratedRegex(@"already-done")]
    private static partial Regex Done();
}
'''


def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_candidate_scan_finds_each_shape_and_skips_generated_ones(
    fix_syslib1045_module, tmp_path
):
    # Arrange
    write(tmp_path, "StringExtensions.cs", SOURCE)
    solution = write(tmp_path, "Foo.slnx", "")

    # Act
    found = fix_syslib1045_module.candidates(
        fix_syslib1045_module.source_files(tmp_path), solution
    )

    # Assert — target-typed `new(...)`, explicit `new Regex(...)`, and the static
    # call; the existing [GeneratedRegex] line is not offered again.
    assert [line for _label, line, _src in found] == [7, 8, 10]


def test_source_files_ignores_build_output(fix_syslib1045_module, tmp_path):
    # Arrange
    write(tmp_path, "Real.cs", "class C { }")
    (tmp_path / "obj" / "Debug").mkdir(parents=True)
    write(tmp_path, "obj/Debug/Generated.cs", "class G { }")

    # Act
    names = {p.name for p in fix_syslib1045_module.source_files(tmp_path)}

    # Assert
    assert names == {"Real.cs"}


def test_snapshot_tracks_content_and_generated_member_count(fix_syslib1045_module, tmp_path):
    # Arrange
    p = write(tmp_path, "A.cs", "[GeneratedRegex(@\"x\")]\nprivate static partial Regex R();\n")

    # Act
    first = fix_syslib1045_module.snapshot([p])

    # Assert
    assert first[p][1] == 1

    # Arrange / Act — a second member changes both hash and count, which is how the
    # loop decides a pass made progress.
    p.write_text(p.read_text(encoding="utf-8") * 2, encoding="utf-8")
    second = fix_syslib1045_module.snapshot([p])

    # Assert
    assert second[p][1] == 2
    assert second[p][0] != first[p][0]


def test_snapshot_is_stable_when_nothing_changes(fix_syslib1045_module, tmp_path):
    # Arrange — equal snapshots are the loop's stop condition.
    p = write(tmp_path, "A.cs", "class C { }")

    # Act / Assert
    assert fix_syslib1045_module.snapshot([p]) == fix_syslib1045_module.snapshot([p])


def test_a_regex_free_file_is_not_a_candidate(fix_syslib1045_module, tmp_path):
    # Arrange
    write(tmp_path, "Plain.cs", 'class C { string S => "new Regex(" ; }')
    solution = write(tmp_path, "Foo.slnx", "")

    # Act — the shape appears only inside a literal, which the scan blanks out.
    found = fix_syslib1045_module.candidates(
        fix_syslib1045_module.source_files(tmp_path), solution
    )

    # Assert
    assert found == []
