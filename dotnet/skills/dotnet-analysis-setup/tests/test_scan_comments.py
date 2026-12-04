"""Tests for scan-comments.py: one end-to-end run over a throwaway source tree."""

SOURCE = """class C
{
    // --- Fields ---
    int a;
    // Stripe caps retries at 3, so stop.
    int b;
    // does the thing quickly
    int c;
}
"""


def run(module, root, monkeypatch, capsys, *extra):
    monkeypatch.setattr("sys.argv", ["scan-comments.py", "--root", str(root), "--no-git", *extra])
    code = module.main()
    return code, capsys.readouterr().out


def test_counts_each_category_and_skips_build_output(scan_comments_module, tmp_path, monkeypatch, capsys):
    (tmp_path / "C.cs").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "obj").mkdir()
    (tmp_path / "obj" / "Skipped.cs").write_text(SOURCE, encoding="utf-8")
    (tmp_path / "Gen.g.cs").write_text(SOURCE, encoding="utf-8")

    code, out = run(scan_comments_module, tmp_path, monkeypatch, capsys)

    assert code == 0
    assert "Scanned 1 files, 3 comments" in out
    assert "COMMENTS redundant 1" in out
    assert "COMMENTS documents 1" in out
    assert "COMMENTS needs-review 1" in out
    assert "COMMENTS dead-code 0" in out
    assert "TOP redundant C.cs 1" in out


def test_details_lists_findings_but_not_documented_comments_by_default(
    scan_comments_module, tmp_path, monkeypatch, capsys
):
    (tmp_path / "C.cs").write_text(SOURCE, encoding="utf-8")

    _, out = run(scan_comments_module, tmp_path, monkeypatch, capsys, "--details")

    assert "FINDING redundant C.cs:3 separator or section label | --- Fields ---" in out
    assert "FINDING needs-review C.cs:7" in out
    assert "Stripe" not in out


def test_a_missing_root_is_an_error(scan_comments_module, tmp_path, monkeypatch, capsys):
    code, _ = run(scan_comments_module, tmp_path / "nope", monkeypatch, capsys)

    assert code == 1
