"""Unit tests for fix-ca1725.py's collision detection — no real `dotnet`
invocations.

The rename itself is Roslyn's. What this script contributes is knowing when NOT to
let the fixer run, because it will happily rename a parameter onto a name the
method body already uses and write `int input = input * 2;`.
"""

CANNED_BUILD_OUTPUT = (
    r"C:\svc\src\A\Job.cs(96,82): warning CA1725: In member Task<object?> "
    r"Job.ExecuteAsync(TaskOrchestrationContext orchestration, IJobExecutionContext "
    r"executionContext), change parameter name orchestration to context in order to match the "
    r"identifier as it has been declared in Task<object?> Base.ExecuteAsync(TaskOrchestrationContext "
    r"context, IJobExecutionContext input) [C:\svc\src\A\A.csproj]" "\n"
    r"C:\svc\src\A\Job.cs(96,118): warning CA1725: In member Task<object?> "
    r"Job.ExecuteAsync(TaskOrchestrationContext orchestration, IJobExecutionContext "
    r"executionContext), change parameter name executionContext to input in order to match the "
    r"identifier as it has been declared in Task<object?> Base.ExecuteAsync(TaskOrchestrationContext "
    r"context, IJobExecutionContext input) [C:\svc\src\A\A.csproj]" "\n"
)

CLEAN_MEMBER = [
    "    public override int Execute(string orchestration, int executionContext)",
    "    {",
    "        Console.WriteLine(orchestration);",
    "        return executionContext;",
    "    }",
]

COLLIDING_MEMBER = [
    "    public override int Execute(string orchestration, int executionContext)",
    "    {",
    "        int input = executionContext * 2;",
    "        return input;",
    "    }",
]


def test_parse_groups_both_renames_under_one_declaration(fix_ca1725_module):
    # Arrange / Act
    sites = fix_ca1725_module.parse_diagnostics(CANNED_BUILD_OUTPUT)

    # Assert — one file, one member, both parameter renames.
    members = next(iter(sites.values()))
    assert members == {96: [("executionContext", "input"), ("orchestration", "context")]}


def test_clean_member_reports_no_collision(fix_ca1725_module):
    hits, reason = fix_ca1725_module.collisions_for(
        CLEAN_MEMBER, 1, [("orchestration", "context"), ("executionContext", "input")]
    )
    assert reason is None
    assert hits == []


def test_local_named_like_the_target_is_a_collision(fix_ca1725_module):
    # Arrange / Act — this is DiracSpace.Services.Forms' actual shape: the fixer would
    # produce `int input = input * 2;`.
    hits, reason = fix_ca1725_module.collisions_for(
        COLLIDING_MEMBER, 1, [("executionContext", "input")]
    )

    # Assert
    assert reason is None
    assert hits == ["input"]


def test_a_swap_between_the_two_parameters_is_a_collision(fix_ca1725_module):
    hits, _reason = fix_ca1725_module.collisions_for(
        CLEAN_MEMBER, 1, [("orchestration", "executionContext")]
    )
    assert hits == ["executionContext"]


def test_a_name_appearing_only_in_a_string_is_not_a_collision(fix_ca1725_module):
    # Arrange — the literal must not be read as code.
    lines = [
        "    public override int Execute(string orchestration, int executionContext)",
        "    {",
        '        Console.WriteLine("input");',
        "        return executionContext;",
        "    }",
    ]

    # Act
    hits, _reason = fix_ca1725_module.collisions_for(
        lines, 1, [("executionContext", "input")]
    )

    # Assert
    assert hits == []


def test_member_range_handles_an_expression_bodied_member(fix_ca1725_module):
    lines = [
        "    public override int Handle(string thing) => thing.Length;",
        "    public int Other => 1;",
    ]
    assert fix_ca1725_module.member_range(lines, 0) == (0, 0)


def test_member_range_finds_the_matching_close_brace(fix_ca1725_module):
    lines = [
        "    public override void Go()",
        "    {",
        "        if (true) { Console.WriteLine(1); }",
        "    }",
        "    public int After => 2;",
    ]
    assert fix_ca1725_module.member_range(lines, 0) == (0, 3)
