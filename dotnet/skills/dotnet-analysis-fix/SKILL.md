---
name: dotnet-analysis-fix
description: Clears one .NET analyzer rule across a .sln or .slnx by running its fix-<rule>.py script — CA1051, CA1305, CA1310, CA1507, CA1720, CA1725, CA1727, CA1822, CA1859, CA2007, CA2016, CA2201, CS1998, IDE0005, IDE0044, IDE0052, IDE0290, SYSLIB1045 or code comments (comments). Dry-runs, then applies once approved.
argument-hint: "[rule-id] [solution]"
allowed-tools: Read Grep Glob Bash(uv run --no-project *fix-*.py:*)
---

This skill clears one analyzer rule, or the `comments` category, across one .NET solution. It runs that rule's script from `scripts/`. It pairs with [`dotnet-analysis-setup`](../dotnet-analysis-setup/SKILL.md), whose verify step lists diagnostics by rule and whose comment scan counts comments by category. It also runs on its own, against any solution whose build reports a rule this skill has a script for.

Each script's module docstring describes what it edits, what it skips, and why. This file decides when to run a script and what to relay around the run. [`CLI-FIX-COVERAGE.md`](./CLI-FIX-COVERAGE.md) records what `dotnet format` can and cannot fix. Read it before writing a new `fix-<rule>.py`.

End state: the rule's sites rewritten in the working tree, and a passing build, or a broken build reverted or repaired with the user's approval. Every write has the user's approval, and nothing is committed.

## Parameters

- **`[rule-id]`** — the diagnostic to clear, e.g. `CA1822`, or `comments` for dead and redundant code comments. When absent, show the Step 1 table and ask which rule.
- **`[solution]`** — path to the `.sln` or `.slnx`, never a service root. When absent, ask.

`{path-to-skill}` is this skill's directory. `{script}` is the script Step 1 resolves.

## Ground rules

1. **One rule, one solution per run.** Never chain a second script without a new request.
2. **Dry-run before every real run.** Approval for the dry run is not approval for the real run. Step 3 asks again.
3. **Never hand-edit source to clear a warning.** If a fix is mechanical, it belongs in a `fix-<rule>.py` here, so the result can be reproduced. The only exception is repairing a build a script broke, with approval (Step 5).
4. **Never leave the build broken.** Step 5 either repairs it or reverts the script's changes.
5. **Never edit `team-baseline.editorconfig`.** Suppressing a rule for the whole team is a [`dotnet-analysis-setup`](../dotnet-analysis-setup/SKILL.md) decision.
6. **Never commit.** The working tree is the output. Committing is the user's call.

## Execution Steps

### Step 1 — Resolve the rule and its script

Match `[rule-id]` against this table:

| Rule                   | Script              | What it does                                                                                     |
| ---------------------- | ------------------- | ------------------------------------------------------------------------------------------------ |
| comments               | `fix-comments.py`   | Removes old commented-out code, and comments the code already says |
| CA1051                 | `fix-ca1051.py`     | Turns visible instance fields into auto-properties (public only by default)                      |
| CA1305, CA1304         | `fix-ca1305.py`     | Adds `CultureInfo.InvariantCulture` to culture-sensitive format and parse calls, plus `TryParse`  |
| CA1310, CA1309, CA1307 | `fix-ca1310.py`     | Makes string comparisons explicitly ordinal                                                      |
| CA1507                 | `fix-ca1507.py`     | Replaces string literals that name a symbol with `nameof(...)`                                   |
| CA1720                 | `fix-ca1720.py`     | Reports parameters named after their type; renames only under a `--map Old=New` policy           |
| CA1725                 | `fix-ca1725.py`     | Renames override parameters to match the base, through the official fixer, with a collision guard |
| CA1727                 | `fix-ca1727.py`     | PascalCases named placeholders in logging message templates                                      |
| CA1822                 | `fix-ca1822.py`     | Marks members that never touch instance data as `static` (private only by default)              |
| CA1859                 | `fix-ca1859.py`     | Narrows interface-typed locals and private fields to the concrete type they hold                 |
| CA2007                 | `fix-ca2007.py`     | Adds `.ConfigureAwait(false)` to awaited tasks                                                   |
| CA2016                 | `fix-ca2016.py`     | Forwards `CancellationToken` to calls that accept one                                            |
| CA2201                 | `fix-ca2201.py`     | Reports throws of reserved exception types; retypes them only under a `--map Old=New` policy     |
| CS1998                 | `fix-cs1998.py`     | Drops `async` from Task methods that never await, returning the finished task by hand            |
| IDE0005                | `fix-ide0005.py`    | Deletes unnecessary `using` directives, repeating until the build reports none                   |
| IDE0044                | `fix-ide0044.py`    | Adds `readonly` to fields that are never reassigned                                              |
| IDE0052                | `fix-ide0052.py`    | Deletes unread private logger fields and their assignments; reports every other unread dependency  |
| IDE0290                | `fix-ide0290.py`    | Converts eligible classes to primary constructors, through `dotnet format style`                 |
| SYSLIB1045             | `fix-syslib1045.py` | Converts run-time `Regex` construction to `[GeneratedRegex]`, repeating the official fixer until done |

- **Script found:** set `{script}` and continue to Step 2.
- **No script:** relay that the rule needs a human decision. The user fixes the code, suppresses the rule below the managed `.editorconfig` region, or leaves it as visible backlog. Stop.

Every script takes `--solution` and `--dry-run`. Every script except `fix-syslib1045.py` also takes `--skip-tests`. Test projects are included by default. Every script is idempotent: a second run reports zero. Each script's `--help` lists its other flags.

### Step 2 — Relay the risk before the dry run

Relay this rule's row of the "Before" column. If the row offers an opt-in flag, ask whether to pass it.

| Rule                   | Before                                                                                                                                                                                 | After                                                                                         |
| ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| comments               | No Roslyn rule flags a comment, so the script classifies them; its docstring and `{path-to-skill}/../../scripts/csharp_comments.py` define the categories. It removes only `dead-code` and `redundant`, never `documents`. A comment goes back only through git. `dead-code` needs git history: outside a repository none is called dead. Read the per-comment lines in the dry run, then pass each `needs-review` comment the user decides to drop as `--remove FILE:LINE`. | Review `git diff`. |
| CA1051                 | A property on a serialized type adds a member to the `System.Text.Json` wire format and to configuration binding. The dry run prints each site's declaring type so contract types can be excluded. It also searches the whole repository, not just the solution, and prints a `REFERENCED OUTSIDE its file` line for any site with outside uses, flagging those inside a string literal as reflection or binding risk. Relay every such line. Underscore-prefixed fields are skipped: they were written as private. `--include-protected` opts in protected fields. | Code outside the solution that binds to the field breaks. The rebuild only catches `ref`/`out` uses (CS0206). |
| CA1305, CA1304         | `--skip-tryparse` runs only the diagnostic-driven pass.                                                                                                                                | Moving persisted dates to ISO 8601 is a separate decision; it needs a migration.              |
| CA1310, CA1309, CA1307 | CA1307 sites change nothing at runtime. CA1310 and CA1309 sites change behaviour. `--comparison` sets the inserted value for every site.                                               | —                                                                                             |
| CA1507                 | —                                                                                                                                                                                      | The value is unchanged, since `nameof(X)` evaluates to the same string. A later rename of the symbol now carries the argument with it. |
| CA1720                 | Without `--map Old=New` the script only reports. The replacement name is the user's decision. Skipped sites are listed with a reason; the script's docstring names them. | A caller passing the old name as a named argument fails with CS1739. |
| CA1725                 | —                                                                                                                                                                                      | A call site that passes a named argument with the old name fails with CS1739.                 |
| CA1727                 | A placeholder name is the structured-log property name. Saved queries, dashboards and alerts keyed on the old casing need updating.                                                     | Repeat the sink caveat with the count.                                                        |
| CA1822                 | Private members only by default. `--include-non-private` breaks callers that use instance syntax (CS0176), and breaks the binary contract for consumers outside the solution.           | On CS0176, drop the receiver at the call site or revert that member.                          |
| CA1859                 | The rule trades "program to the interface" for micro-performance. The team may prefer to suppress it through `dotnet-analysis-setup`.                                                   | —                                                                                             |
| CA2007                 | ASP.NET Core and gRPC services have no synchronization context, so in an application this changes nothing at run time and adds noise to every await. Prefer suppressing the rule through `dotnet-analysis-setup`; run the script for library code. It does not clear SonarQube's "async method lacks 'await' operators", which is CS1998. | Test frameworks that install a synchronization context can behave differently. A site whose type has no `ConfigureAwait` fails with CS1061. |
| CA2016                 | Forwarding a token lets a call that used to run to completion be cancelled. A call that must finish needs an explicit `CancellationToken.None`, which the script never chooses.         | —                                                                                             |
| CA2201                 | Without `--map Old=New` the script only reports. The replacement type is the user's decision. Argument exceptions are refused.                                                          | A caller catching the old type no longer catches the throw.                                   |
| CS1998                 | A clean build does not mean no sites: the script also scans the source for `async` methods without `await`, because some compilers never report this warning. The warning SonarQube reports as "This async method lacks 'await' operators". If the method was meant to do I/O, awaiting it is the real fix and a person's edit. An exception in the body is thrown at the call instead of being captured in the returned task. Skipped sites are listed with a reason; the script's docstring names them. | Check callers that hold the task before awaiting it. |
| IDE0005                | Needs `GenerateDocumentationFile`, which the `recommended` and `strict` levels set. Without it a zero count means nothing.                                                              | —                                                                                             |
| IDE0044                | —                                                                                                                                                                                      | —                                                                                             |
| IDE0052                | Dependency sites are skipped unless `--include-dependencies` is passed. An unread dependency can be the real bug.                                                                      | Relay the constructor parameters the script lists as now unused.                              |
| IDE0290                | The script rewrites class declarations and deletes constructors and fields.                                                                                                            | Review the diff and run the test suite before keeping it. A passing build is not enough.      |
| SYSLIB1045             | `dotnet build` never reports this rule. The dry run is a heuristic scan, not the analyzer's verdict.                                                                                   | Rename the generated `MyRegex*` methods, and decide whether to keep `RegexOptions.Compiled`.  |

### Step 3 — Run the dry run

```bash
uv run --no-project "{path-to-skill}/scripts/{script}" --solution "[solution]" --dry-run
```

Add the opt-in flags the user approved in Step 2.

- **Sites found (exit 0):** relay the per-site lines and labels the script prints, not just the count. Ask whether to run for real, and name the flags.
- **No sites (exit 0):** relay the zero and stop.
- **Dirty tree (exit 1):** `fix-ca1725.py` and `fix-syslib1045.py` refuse to run on a dirty tree. Relay the refusal and stop. The user commits or stashes their work first.
- **Any other exit 1:** relay stderr verbatim and stop.
- **User declines the real run:** stop. Nothing was written.

### Step 4 — Run the script

Run only after the user approves the real run in Step 3.

```bash
uv run --no-project "{path-to-skill}/scripts/{script}" --solution "[solution]"
```

- **Build passes (exit 0):** relay the summary and this rule's row of the Step 2 "After" column.
- **Build broken (exit 1):** go to Step 5.

To undo a run, `git restore` the files the script lists as changed.

### Step 5 — Resolve a broken build

`fix-ide0005.py`, `fix-ide0052.py`, `fix-ide0290.py` and `fix-ca1822.py` delete or restructure code, so they are the scripts most likely to break the build. When `fix-ca1822.py` breaks it, the errors are at call sites, not at the declaration. Every script rebuilds after it writes, prints each error with its location, and exits 1.

Relay the errors and ask which path to take:

- **Repair:** name each source edit before making it, then rebuild.
- **Revert:** `git restore` the files the script changed, then rebuild.

Never end the run with the build broken.
