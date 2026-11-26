"""Unit tests for fix-comments.py's removal step — no `dotnet` invocations.

What is tested is that only comments change: neighbouring code stays, trailing
comments leave their code behind, and blank lines a removal strands are tidied.
"""

from csharp_comments import classify_text, find_groups


def remove(module, source, only=None):
    """Remove every group, or those starting on the lines in `only`."""
    groups = [g for g in find_groups(source) if only is None or g.start_line in only]
    return module.remove_groups(source, groups)


def test_whole_line_comment_is_deleted(fix_comments_module):
    source = "class C\n{\n    // narrated\n    int x;\n}\n"

    result, removed, skipped = remove(fix_comments_module, source)

    assert result == "class C\n{\n    int x;\n}\n"
    assert len(removed) == 1 and not skipped


def test_trailing_comment_leaves_its_code(fix_comments_module):
    source = "class C\n{\n    int x; // the counter\n}\n"

    result, _, _ = remove(fix_comments_module, source)

    assert result == "class C\n{\n    int x;\n}\n"


def test_a_multi_line_block_comment_is_deleted_whole(fix_comments_module):
    source = "class C\n{\n    /* one\n       two */\n    int x;\n}\n"

    result, _, _ = remove(fix_comments_module, source)

    assert result == "class C\n{\n    int x;\n}\n"


def test_code_after_a_block_comment_on_its_last_line_is_never_lost(fix_comments_module):
    source = "class C\n{\n    /* tag */ int x;\n}\n"

    result, removed, skipped = remove(fix_comments_module, source)

    assert result == source
    assert not removed and len(skipped) == 1


def test_removal_does_not_leave_a_doubled_blank_line(fix_comments_module):
    source = "class C\n{\n    int a;\n\n    // gone\n\n    int b;\n}\n"

    result, _, _ = remove(fix_comments_module, source)

    assert result == "class C\n{\n    int a;\n\n    int b;\n}\n"


def test_removal_does_not_leave_a_blank_line_after_an_opening_brace(fix_comments_module):
    source = "class C\n{\n    // gone\n\n    int a;\n}\n"

    result, _, _ = remove(fix_comments_module, source)

    assert result == "class C\n{\n    int a;\n}\n"


def test_removal_does_not_leave_a_blank_line_before_a_closing_brace(fix_comments_module):
    source = "class C\n{\n    int a;\n\n    // gone\n}\n"

    result, _, _ = remove(fix_comments_module, source)

    assert result == "class C\n{\n    int a;\n}\n"


def test_crlf_line_endings_survive(fix_comments_module):
    source = "class C\r\n{\r\n    // gone\r\n    int x; // too\r\n}\r\n"

    result, _, _ = remove(fix_comments_module, source)

    assert result == "class C\r\n{\r\n    int x;\r\n}\r\n"


def test_only_the_named_comment_goes(fix_comments_module):
    source = "class C\n{\n    // keep this one: it matters because of the vendor\n    int a;\n    // gone\n    int b;\n}\n"

    result, removed, _ = remove(fix_comments_module, source, only={5})

    assert "keep this one" in result and "gone" not in result
    assert len(removed) == 1


def test_classify_then_remove_clears_only_dead_and_redundant(fix_comments_module):
    source = (
        "class C\n{\n    // --- Fields ---\n    int a;\n"
        "    // Stripe caps retries at 3, so stop.\n    int b;\n"
        "    // var old = Compute(a);\n    int c;\n}\n"
    )
    ages = {n: 400 for n in range(1, 12)}

    found = classify_text(source, "C.cs", ages=ages)
    picked = [f.group for f in found if f.category in ("dead-code", "redundant")]
    result, _, _ = fix_comments_module.remove_groups(source, picked)

    assert result == "class C\n{\n    int a;\n    // Stripe caps retries at 3, so stop.\n    int b;\n    int c;\n}\n"
