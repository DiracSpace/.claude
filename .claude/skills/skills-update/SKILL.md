---
name: skills-update
description: Updates the skills in this repository's dotnet plugin from a source plugin. Copies each skill and the shared scripts it runs, replaces brand names with generic ones, and reports added, changed and removed files before it writes. Runs the copied skills' tests afterward.
argument-hint: "<source> [skill-name]"
allowed-tools: Read Grep Glob Bash(uv run --no-project *sync_skills.py:*) Bash(uv run pytest:*)
---

This skill brings the skills in the [`dotnet`](../../../dotnet/) plugin up to date with a source plugin. The script [`sync_skills.py`](./sync_skills.py) copies the files and removes the brand names; this file decides what to sync, what to ask, and what to report.

The `dotnet` plugin is a de-branded copy. Edit a skill upstream and run this skill. A hand edit under `dotnet/` is overwritten by the next run.

End state: every in-scope file under `dotnet/` equals the source file after scrubbing, no brand token remains, the copied skills' tests pass, and nothing is committed.

## Parameters

- **`<source>`** — the source plugin root, the directory holding `.claude-plugin/plugin.json`. Refuse any other directory. Ask when absent.
- **`[skill-name]`** — one skill to sync, by directory name. Defaults to every skill already in `dotnet/skills/`. Name a skill that is not there yet to add it. Refuse a name the source does not hold.

`{destination}` is `dotnet/`, relative to this file at `../../../dotnet/`. It is not a parameter. `{path-to-skill}` is this skill's own directory.

## Ground rules

1. **Never write to `<source>`.** Read it and nothing else. Never fetch, pull or check out in it.
2. **Dry-run first.** Every write follows a dry-run the user has seen. Approval for one run is not approval for the next.
3. **Never apply with residue.** A `RESIDUE` line means a brand token survived the scrub. Clear it in Step 3 before any write.
4. **Confirm deletions and local edits separately.** A `REMOVED` file and a locally edited file under `{destination}` are lost on apply.
5. **Never commit.** Leave the changes in the working tree.
6. **Do not edit the copies by hand.** A wrong result is a missing rule in `build_scrub_rules`. Fix the rule, then re-run.

## Execution Steps

### Step 1 — Resolve the scope

Check that `<source>` holds `.claude-plugin/plugin.json`. Stop if it does not.

List `{destination}`'s skills from `{destination}/skills/*/`. The scope is `[skill-name]` when given, otherwise that list.

For each skill in scope that is new to `{destination}`, `Grep` its source `SKILL.md`, scripts and tests for `scripts/` references. Name each shared script it finds as `--script {file}`. A shared script that `{destination}` already holds needs no flag.

Report the scope: the skills, the shared scripts, and the source path.

### Step 2 — Dry-run

Run the script from the session's working directory, adding one `--skill` per skill in scope and one `--script` per new shared script:

```bash
uv run --no-project "{path-to-skill}/sync_skills.py" --source "<source>" --dest "{destination}" --skill "{skill}"
```

It prints `ADDED`, `CHANGED`, `REMOVED`, `UNCHANGED`, `RESIDUE` and `MODE` lines, and exits 0, 1 or 2.

- **Exit 0:** continue to Step 4.
- **Exit 1:** the output holds `RESIDUE` lines. Continue to Step 3.
- **Exit 2:** relay the error and stop. The source or a name is wrong.

### Step 3 — Clear the residue

`Read` the file each `RESIDUE` line names, at that line. Add a rule to `build_scrub_rules` in `{path-to-skill}/sync_skills.py` that rewrites the token to a generic form, ahead of any general rule it would match. Re-run Step 2.

Ask the user for the replacement when the token is a name, not a prefix, and the generic form is not obvious.

### Step 4 — Report the changes

Report one table of the `ADDED`, `CHANGED` and `REMOVED` files, grouped by skill, with the `UNCHANGED` count. Report "up to date" and stop when no file was added, changed or removed.

Run `git status --porcelain -- {destination}`. List every path it returns that is a `CHANGED` or `REMOVED` file. Those hold uncommitted local work.

### Step 5 — Apply

Ask which skills to apply, and confirm each `REMOVED` file and each listed local edit by name. Skip a skill the user declines.

Undo an apply with `git restore -- {destination}`, then delete the `ADDED` files.

Re-run the Step 2 command with `--apply`, restricted to the approved skills and scripts.

### Step 6 — Verify

Re-run the Step 2 command without `--apply`. It must report no `ADDED`, `CHANGED` or `REMOVED` file for the approved skills.

Run the tests of the copied skills:

```bash
uv run pytest dotnet
```

Report what was applied, the dry-run result, and the test result. A failing test is reported with its output, never hidden. Name every skill the user declined, so the next run does not present it as a surprise.

State the version bump that `dotnet/.claude-plugin/plugin.json` needs under "Plugin versions" in the root `CLAUDE.md`, sized by the largest change the run applied. Apply it only when the user asks.
