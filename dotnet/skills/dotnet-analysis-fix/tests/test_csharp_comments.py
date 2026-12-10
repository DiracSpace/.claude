"""Unit tests for csharp_comments.py, the classifier behind the comment scan and fix.

The categories are heuristics, so each test pins one rule and one counter-example:
a comment the rule removes, and a near neighbour it must keep.
"""

import pytest
from csharp_comments import (
    DEAD_CODE, DOCUMENTS, NEEDS_REVIEW, REDUNDANT, classify_text, find_groups, looks_like_code,
)

OLD = 400  # days; past the default 180-day threshold


def categories(source, ages=None):
    """-> [(first line, category)] for every comment group in a class body snippet."""
    text = "class C\n{\n" + source + "\n}\n"
    found = classify_text(text, "C.cs", ages={} if ages is None else ages)
    return [(f.group.start_line - 2, f.category) for f in found]


def one(source, ages=None):
    result = categories(source, ages)
    assert len(result) == 1, result
    return result[0][1]


@pytest.mark.parametrize(
    "line",
    [
        "    // --- Properties ---",
        "    // ==========",
        "    // constructor",
        "    // Step 2: save",
        "    // Added by jdoe on 2021-03-01",
        "    // Author: someone",
        "    // TODO fix this",
        "    //",
    ],
)
def test_noise_with_no_information_is_redundant(line):
    assert one(line + "\n    int x;") == REDUNDANT


@pytest.mark.parametrize(
    "line",
    [
        "    // TODO(AB#123): drop after the migration",
        "    // TODO remove once the vendor fixes 503s",
        "    // Stripe caps webhook retries at 3, so stop here.",
        "    // Ordering matters: the lock must be taken before the read.",
        "    // Workaround for a vendor bug; see https://example.com/issue/9",
        "    // ReSharper disable once InconsistentNaming",
    ],
)
def test_a_reason_a_ticket_or_a_directive_is_documented(line):
    assert one(line + "\n    int x;") == DOCUMENTS


def test_a_license_header_at_the_top_of_the_file_is_kept():
    found = classify_text("// Copyright (c) DiracSpace\nclass C { }\n", "C.cs", ages={})

    assert [f.category for f in found] == [DOCUMENTS]


@pytest.mark.parametrize(
    "comment, code",
    [
        ("// increment the counter", "counter++;"),
        ("// return the result", "return result;"),
        ("// loop over users", "foreach (var user in users)"),
        ("// create a new order", "var order = new Order();"),
    ],
)
def test_a_comment_that_restates_the_next_line_is_redundant(comment, code):
    assert one(f"    void M()\n    {{\n        {comment}\n        {code}\n    }}") == REDUNDANT


def test_a_restatement_that_also_gives_a_reason_is_kept():
    source = "    void M()\n    {\n        // retry the call because the vendor drops the first one\n        Retry(call);\n    }"

    assert one(source) == DOCUMENTS


def test_a_short_unexplained_comment_needs_review():
    assert one("    void M()\n    {\n        // does the thing quickly\n        Run();\n    }") == NEEDS_REVIEW


def test_a_long_comment_with_no_marker_is_still_documentation():
    comment = "    // The quarterly report is generated for the previous fiscal period only"

    assert one(comment + "\n    int x;") == DOCUMENTS


def test_signature_echo_docs_are_redundant_and_real_docs_are_kept():
    echo = (
        "    /// <summary>Gets the user.</summary>\n"
        "    /// <param name=\"userId\">The user id.</param>\n"
        "    public User GetUser(int userId) => null;"
    )
    real = (
        "    /// <summary>Loads the user, or null when the tenant has been archived.</summary>\n"
        "    public User GetUser(int userId) => null;"
    )

    assert one(echo) == REDUNDANT
    assert one(real) == DOCUMENTS


def test_remarks_and_exceptions_keep_a_doc_comment():
    source = (
        "    /// <summary>Gets the user.</summary>\n"
        "    /// <exception cref=\"KeyNotFoundException\">Missing.</exception>\n"
        "    public User GetUser(int userId) => null;"
    )

    assert one(source) == DOCUMENTS


def test_old_commented_out_code_is_dead_and_young_code_needs_review():
    source = "    // var old = Compute(id);\n    // old.Save();\n    int x;"

    assert one(source, ages={3: OLD, 4: OLD}) == DEAD_CODE
    assert one(source, ages={3: OLD, 4: 5}) == NEEDS_REVIEW  # the newest line decides
    assert one(source, ages={}) == NEEDS_REVIEW  # no history: never called dead


def test_prose_is_not_mistaken_for_commented_out_code():
    assert not looks_like_code("We call the vendor, then retry.")
    assert looks_like_code("var old = Compute(id);\nold.Save();")
    assert looks_like_code("if (x)\n{\n    Run();\n}")


def test_adjacent_line_comments_merge_but_code_and_prose_do_not():
    text = "class C\n{\n    // first line of prose\n    // second line of prose\n    // var x = 1;\n    int y;\n}\n"

    groups = find_groups(text)

    assert [(g.start_line, g.end_line) for g in groups] == [(3, 4), (5, 5)]


def test_a_todo_line_is_never_merged_into_a_code_block():
    text = "class C\n{\n    // x.Run();\n    // TODO fix this\n    int y;\n}\n"

    assert [(g.start_line, g.end_line) for g in find_groups(text)] == [(3, 3), (4, 4)]


def test_comment_markers_inside_strings_are_not_comments():
    text = 'class C\n{\n    string s = "// not a comment"; // real\n}\n'

    groups = find_groups(text)

    assert [g.text for g in groups] == ["real"]
    assert groups[0].trailing


def test_a_commented_out_block_is_removed_whole_not_in_pieces():
    block = (
        "    //var response = new Response\n"
        "    //{\n"
        "    //    Id = request.Id,\n"
        "    //};\n"
        "\n"
        "    //var result = await dispatcher.QueryAsync(\n"
        "    //    new Query(request.Id.ToGuid(),\n"
        "    //        Enum.TryParse(x, out var v)\n"
        "    //            ? a\n"
        "    //            : b),\n"
        "    //    token);\n"
        "\n"
        "    //else\n"
        "    //return response;"
    )
    text = "class C\n{\n" + block + "\n}\n"
    ages = {n: OLD for n in range(1, 40)}

    found = classify_text(text, "C.cs", ages=ages)

    assert [f.category for f in found] and {f.category for f in found} == {DEAD_CODE}


def test_a_block_neighbour_that_is_prose_is_not_pulled_in():
    text = (
        "class C\n{\n"
        "    // This is retained because the vendor requires the old call order.\n"
        "\n"
        "    //var a = Foo();\n"
        "    //Bar(a);\n"
        "}\n"
    )
    ages = {n: OLD for n in range(1, 20)}

    found = classify_text(text, "C.cs", ages=ages)

    assert [f.category for f in found] == [DOCUMENTS, DEAD_CODE]
