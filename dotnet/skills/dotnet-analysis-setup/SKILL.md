---
name: dotnet-analysis-setup
description: Configures Roslyn CA and IDE analyzers for one .NET service at a minimum, recommended or strict AnalysisLevel. Writes CodeAnalysis.props, an import block in Directory.Build.props and a managed .editorconfig region, then builds and reports diagnostics by rule and comments by category.
argument-hint: "[service-root] [level] [--dry-run]"
allowed-tools: Read Grep Glob Bash(uv run --no-project *-analysis.py:*) Bash(uv run --no-project *scan-comments.py:*)
---

# .NET Code Analysis Setup

## Overview

Configures the code analysis built into the .NET SDK for one .NET service: [code quality (CAxxxx) rules](https://learn.microsoft.com/en-us/dotnet/fundamentals/code-analysis/overview), [code-style (IDExxxx) rules](https://learn.microsoft.com/en-us/dotnet/fundamentals/code-analysis/style-rules/), and the [compiler's error and warning options](https://learn.microsoft.com/en-us/dotnet/csharp/language-reference/compiler-options/errors-warnings). It offers three levels, each stricter than the last:

| Level         | Posture             | What it sets                                                                                                                                                                                                                                                                                                                       |
| ------------- | ------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `minimum`     | Zero build friction | `AnalysisLevel 8.0-minimum`; generated-code exemptions; `CodeAnalysisTreatWarningsAsErrors=false`, so the newly promoted CA warnings never break a project that sets `TreatWarningsAsErrors` in its own csproj. Makes the implicit SDK defaults explicit and adds the hook later levels build on.                                                    |
| `recommended` | Sane team default   | `AnalysisLevel 8.0-recommended`, `EnforceCodeStyleInBuild`, a curated set of style rules as build warnings (unused usings, members and parameters, readonly, naming), and doc-comment warnings suppressed (`CS1591` et al.). The curated rules are also listed in `WarningsNotAsErrors` and CA rules stay non-breaking, so this level adds warnings but never breaks a build, even in a project with its own `TreatWarningsAsErrors`. |
| `strict`      | Aspirational gate   | `AnalysisLevel 8.0-all` and `TreatWarningsAsErrors` for everything — compiler, nullable, style and CA rules alike — plus every Style-category rule and formatting as warnings that become errors. Only NuGet package-graph warnings (NU16xx, NU1701, NU19xx) stay warnings: they describe dependency state, not the code under check. A service that has not been cleaned up fails its build. That is the intent.                    |

It writes three files at the config root, the directory holding the service's `.sln` or `.slnx` (usually `src/`):

- `CodeAnalysis.props`: owned entirely by this skill and regenerated in full on every apply.
- `Directory.Build.props`: only the managed import block. Everything else in the file is preserved byte for byte.
- `.editorconfig`: a managed region at the top of the file. Existing keys below it win, so suppressions the service already has keep working.

`AnalysisLevel` is pinned to `8.0`, so the diagnostics stay the same whatever SDK is installed. Every property group is conditioned so that the `WorkerExtensions` project Azure Functions generates is exempt. A project opts out with `<CodeAnalysisDisabled>true</CodeAnalysisDisabled>`.

The generated props also carries one opt-out that `.editorconfig` cannot express. `NoWarnGeneratedFunctionsObsolete` is a target that adds `CS0618` to `NoWarn` for Azure Functions projects. The Functions Worker SDK generates `GeneratedFunctionExecutor.g.cs`, which references members the SDK itself marks `[Obsolete]`. Roslyn does not apply `.editorconfig` analyzer config to source-generator output, so only an MSBuild `NoWarn` suppresses it. It is a `Target`, not a `PropertyGroup`, because `$(AzureFunctionsVersion)` is still empty when `Directory.Build.props` is evaluated. A target's condition is evaluated when the target runs. `NoWarn` applies to the whole project, so it also hides a genuine `CS0618` in that project's hand-written code.

The props marker carries a version. `_analysis_common.py` explains when to bump it.

End state: the three files at the config root at `[level]`, foreign content in the shared files untouched, no `.csproj` edited, nothing committed, and a verify result relayed by rule.

## Team baseline

`team-baseline.editorconfig`, in this skill's directory, holds the rules the team has opted out of everywhere. The header comment in that file explains how to maintain it. Apply copies it into the managed `.editorconfig` region of every service at every level, after the level's own rules. Precedence, lowest to highest: level rules → team baseline → the service's own `.editorconfig` content.

To add or drop a team-wide opt-out, edit that file and nothing else, then re-run apply for each service that should pick up the change. Apply validates the file and refuses to run on a malformed one.

Relay two consequences when the user asks about the baseline:

- **An edit is an org-wide decision.** Every service re-applied afterward inherits it.
- **An edit does not reach configured services on its own.** They keep their region until apply runs against them again. The scan reports the drift: `idempotency.already_configured` turns `false` at the same level.

A per-service exception goes below the managed region in that service's own `.editorconfig`, never in the baseline.

## Parameters

- **`[service-root]`** — path to the service's root directory, e.g. `backend/DiracSpace.Services.Forms`. When absent and the context does not name one, ask. Pass the service root, not `src/`. The scripts find the `.sln` or `.slnx` themselves.
- **`[level]`** — `minimum`, `recommended` or `strict`. When absent, ask after the scan; never guess. Recommend `minimum` for a first adoption and `recommended` as the team default.
- **`[--dry-run]`** — preview. Pass `--dry-run` to the apply script. It reports every planned change and writes nothing.

`{path-to-skill}` is this skill's directory. `{config-root}` is the solution's directory, which the scan reports.

## Ground rules

1. **One service per run.** Never scan or write outside `[service-root]`. Never create a config layer at the repository root or the backend root.
2. **Never edit a `.csproj`.** A property already set in a csproj overrides the level by MSBuild evaluation order. The scan reports it, and a human decides.
3. **Never rewrite foreign content** in `Directory.Build.props` or `.editorconfig`. The scripts own only their marked block and region. Never hand-edit `CodeAnalysis.props`. Change it only through `apply-analysis.py`.
4. **Never edit `team-baseline.editorconfig` unprompted.** Change a rule only when the user names that rule, and always add a comment that says why. Re-applying the new baseline to other services is a separate request. Never fan out across the repository.
5. **Leave `legacy/` trees outside the config root alone.** The scan flags them. Extending coverage to them is a human decision.
6. **SDK analyzers only.** Never add StyleCop, Roslynator or Sonar analyzer packages. SonarQube runs separately in CI.
7. **Confirm the level before every apply.** Step 3 holds the confirmation. `--force` needs a separate warning (Step 4).
8. **Never commit.** Apply changes only the working tree. Committing is the user's call.

## Execution Steps

### Step 1 — Determine the target service root

Confirm that `[service-root]` exists and contains `.csproj` files. The scripts find the config root themselves, including flat layouts where the solution sits at the service root.

- **Found:** continue to Step 2.
- **Missing, or no `.csproj` files:** relay what is missing and ask for another path. Stop until the user gives one.

### Step 2 — Run the scan script (read-only)

The script lives in this skill's `scripts/` directory:

```
scan-analysis.py
```

Run it from the session's working directory, substituting `{path-to-skill}`:

```bash
uv run --no-project "{path-to-skill}/scripts/scan-analysis.py" --root "[service-root]"
```

- **Exit 0:** prints one JSON document with the config root, every project (with target frameworks and any per-project properties that override the baseline), the current level, the state of the three files, `team_baseline`, `hazards` and `warnings`. Continue to Step 3.
- **Exit 1:** `--root` is not a directory, or there is no `.sln`, `.slnx` or `.csproj`. Relay stderr and stop.

### Step 3 — Relay the scan and confirm the level

Relay, in plain language:

- The config root, the project count, and `current_level`, if any.
- `team_baseline.suppressed_rules`: the rules the team opted out of everywhere.
- Every `hazards` entry verbatim. The Human-only steps table below explains each type.
- Whether the managed region's `root = true` cuts anything off: when no `parent_editorconfig_found` hazard is present, say that no `.editorconfig` exists above the config root and nothing is lost. A reviewer will ask.
- Every `warnings` entry, especially `preexisting_csproj_analysis_property`. Those csproj properties override the level, and this skill never edits a csproj.
- `idempotency.already_configured`. When it is `true` at the requested level, a re-run changes nothing. When it is `false` at the same level, the team baseline changed since the service was configured, and a re-run picks the change up.

For `strict`, warn that every warning, including every CA rule, becomes a build error. The expected first outcome is a failed build with a readable report.

Then confirm `[level]`:

- **No level given:** ask which level. A user who only wanted the current level stops here, with nothing written.
- **Confirmed:** continue to Step 4.
- **Declined:** stop. Nothing was written.

### Step 4 — Run the apply script

The script lives in this skill's `scripts/` directory:

```
apply-analysis.py
```

Run it from the session's working directory, substituting `{path-to-skill}`:

```bash
uv run --no-project "{path-to-skill}/scripts/apply-analysis.py" --root "[service-root]" --level [level]
```

Add `--dry-run` when `[--dry-run]` was given. Switching levels needs no flag, because the scripts own all managed content and replace it cleanly.

The script prints one `WROTE`, `UPDATED` or `UNCHANGED` line per file, a `LEVEL <old> -> <new>` line, `PRESERVED …` lines confirming foreign content survived, a `TEAM BASELINE …` line naming the embedded opt-outs, any `WARNING: …` lines, and a summary ending in `Files written: N`.

- **Written (exit 0):** relay the lines and continue to Step 5.
- **`No changes: …` (exit 0):** the level is already applied. Relay it and stop.
- **Dry run (exit 0):** relay the planned changes and stop. Skip Step 5, because nothing was written.
- **Hand-edited props (exit 1):** `CodeAnalysis.props` no longer matches its canonical render. Warn the user that `--force` overwrites the whole file and discards the edit. Re-run with `--force` only on their approval.
- **Any other exit 1:** relay stderr verbatim and stop. Never repair the partial state by hand.

To undo an apply, `git restore` the three files, or delete any the run created.

### Step 5 — Verify

The script lives in this skill's `scripts/` directory:

```
verify-analysis.py
```

Run it from the session's working directory, substituting `{path-to-skill}`:

```bash
uv run --no-project "{path-to-skill}/scripts/verify-analysis.py" --root "[service-root]"
```

It runs `dotnet restore` and `dotnet build --no-restore` against the solution. It prints `PASSED dotnet build` or `FAILED dotnet build (N errors)`, then `DIAG <rule> <severity> <count> <example-location>` lines sorted by count (top 20; `--summary-top N` changes that), then a totals line.

Relay the result against the level's expectation:

| Level         | Expected result                                                                                                                                                                          |
| ------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `minimum`     | PASS, with few or no new diagnostics.                                                                                                                                                    |
| `recommended` | PASS. A nonzero warning count is the backlog the team can now see.                                                                                                                       |
| `strict`      | FAIL on a service nobody has cleaned up yet, with a per-rule error report. The skill is working as intended. Relay the top rule IDs and counts so the user can fix the code, suppress specific rules, or step down a level. |

- **Exit 0:** the build succeeded, warnings allowed. Continue to Step 6.
- **Exit 1:** the build or restore failed, or the `dotnet` CLI is missing. Relay the output and check the Human-only steps table. Continue to Step 6 only when the failure is the expected `strict` result.

### Step 6 — Report comment findings

No Roslyn rule flags a stale or redundant comment, so this step is the warning. It is read-only. Skip it when Step 4 was a dry run.

The script lives in this skill's `scripts/` directory:

```
scan-comments.py
```

Run it from the session's working directory, substituting `{path-to-skill}`:

```bash
uv run --no-project "{path-to-skill}/scripts/scan-comments.py" --root "[service-root]"
```

It prints `Scanned N files, M comments`, one `COMMENTS <category> <count>` line per category, and `TOP <category> <file> <count>` lines for the files with most of each. The categories and the rules behind them are in the module docstring of `{path-to-skill}/../../scripts/csharp_comments.py`.

| Category       | Relay as                                                                                      |
| -------------- | --------------------------------------------------------------------------------------------- |
| `dead-code`    | A warning: commented-out code that git history shows is old. `dotnet-analysis-fix` clears it |
| `redundant`    | A warning: the code already says it. `dotnet-analysis-fix` clears it                           |
| `needs-review` | A question: the rules cannot settle it. List them with `--details --category needs-review`      |
| `documents`    | No action: the comment carries a reason the code cannot                                        |

- **Exit 0:** relay the counts and the top files. Continue to Step 7.
- **Exit 1:** `--root` is not a directory. Relay stderr and continue to Step 7.

### Step 7 — Offer remediation

Offer [`dotnet-analysis-fix`](../dotnet-analysis-fix/SKILL.md) for each finding below, one rule per run, passing `{config-root}`'s solution. Never start it unprompted.

- **The `DIAG` table lists rules:** pass one rule ID.
- **Step 6 counted `dead-code` or `redundant` comments:** pass `comments`.

## Human-only steps the script surfaces

| Symptom                                                  | Meaning                                                                                                                                                                                      | Fix                                                                                                                                                                                                                                         |
| -------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `azure_functions_worker` hazard                          | The Functions SDK generates a `WorkerExtensions.csproj` under `obj/` that inherits `Directory.Build.props`. The generated props exempts it through an MSBuild condition                       | Normally nothing to do. If a build fails inside `WorkerExtensions`, report it: the condition should have prevented it                                                                                                                           |
| CS0618 in `GeneratedFunctionExecutor.g.cs`               | The Functions Worker SDK generator emits code that references members it marks `[Obsolete]`. The service's source has nothing to fix, and the file is regenerated on every build           | Already handled by the `NoWarn;CS0618` target described in the Overview. If it still fires, check that the project sets `AzureFunctionsVersion`                                                                                              |
| `grpc_codegen` hazard                                    | The project generates C# from `.proto` files. Generated sources are tagged auto-generated and exempt from IDE rules, but compiler warnings can still surface there at `strict`                | If strict errors point into `obj/**/Protos`, suppress those rules below the managed `.editorconfig` region, or keep the service at `recommended`                                                                                            |
| `legacy_tree_outside_config_root` hazard                 | `.csproj` files exist outside the solution's directory, e.g. a `legacy/` tree. They do not receive the analysis config                                                                       | Expected. Extend coverage by hand only if the team decides to                                                                                                                                                                                |
| `parent_editorconfig_found` hazard                       | An `.editorconfig` exists above the config root. The managed region's `root = true` stops inheriting from it                                                                               | Confirm the parent file was not load-bearing for this service. If it was, copy the needed keys below the managed region                                                                                                                      |
| `resharper_editorconfig_keys` hazard                     | The service's `.editorconfig` carries ReSharper-specific keys that can disagree with the managed baseline                                                                                     | The existing keys still win, because they sit below the managed region. If ReSharper and the build disagree, reconcile by hand                                                                                                               |
| `mixed_target_frameworks` hazard                         | Some projects target frameworks other than net8.0, while `AnalysisLevel` is pinned to `8.0`                                                                                                   | The analyzers still run. Relay it in case a TFM upgrade is planned                                                                                                                                                                           |
| `multiple_solutions` hazard                              | Solutions exist in more than one directory. The scan chose the shallowest, preferring `src/`                                                                                                  | Confirm the chosen config root before applying                                                                                                                                                                                               |
| `preexisting_csproj_analysis_property` warning           | A csproj declares a property such as `TreatWarningsAsErrors`, `LangVersion` or `NoWarn` that overrides the level for that project                                                            | Leave it, since per-project overrides are legitimate, or remove it from the csproj by hand so the level applies everywhere                                                                                                                   |
| apply exits 1 with `team-baseline.editorconfig line N …` | The team baseline is malformed: a stray `root` declaration, a reproduced BEGIN/END marker, or a line that is not a comment, section header or `key = value`                                     | Fix that line in the skill's `team-baseline.editorconfig`. Nothing was written, so re-run apply                                                                                                                                              |
| A rule the team opted out of still fires                 | The service was configured before the opt-out was added, or a csproj or `.editorconfig` key below the managed region re-enables it                                                           | Re-run apply for that service. If it still fires, look for a `dotnet_diagnostic.<ID>.severity` below the managed region or a `WarningsAsErrors` in the csproj                                                                                |
| `hand_edited_props` warning, or apply refuses with exit 1 | `CodeAnalysis.props` no longer matches its canonical render                                                                                                                         | Move the edit where it belongs: a per-rule severity below the managed `.editorconfig` region, or `CodeAnalysisDisabled` in one csproj. Then re-run apply with `--force` after warning the user that the hand edit is discarded |
| `strict` build fails with many errors                    | Every warning is an error at `strict`, CA rules included                                                                                                                                       | Fix the code rule by rule, add `dotnet_diagnostic.<ID>.severity = none` below the managed region for rules the team rejects, set `CodeAnalysisDisabled` for vendored projects, or re-apply at `recommended`                         |
| `FAILED dotnet build verification: dotnet CLI not found on PATH` | The .NET SDK is not installed or not on PATH                                                                                                                                  | Install the .NET SDK or fix PATH, then re-run verify                                                                                                                                                                                         |
| `dotnet restore` fails with 401 or 403                   | Package feed authentication is not set up on this machine. Unrelated to the analysis config                                                                                                   | Configure the feed credentials, e.g. a GitHub Packages PAT, then re-run verify                                                                                                                                                              |
| `No changes: level '…' already applied`                  | The three files are already in their final state for that level                                                                                                                               | Expected. Pass a different `--level` to switch                                                                                                                                                                                              |
