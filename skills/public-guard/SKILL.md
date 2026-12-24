---
name: public-guard
description: Checks what is about to become public in the ~/.claude repository for anything that shows how the user's worlds are built, and runs automatically before every commit, push and pull request text there. Use before committing or pushing in this repository, when the hook blocked a command, or to check the work by hand.
argument-hint: "[--push]"
allowed-tools: Read Edit Bash(uv run --script *public_guard.py scan*)
---

This repository is public. A hook, [`scripts/public_guard.py`](./scripts/public_guard.py), reads what a `git commit`, `git push` or `gh pr/issue create|edit|comment|review` would publish, from the Bash and PowerShell tools, on Windows and Linux. A fresh model review follows [`RUBRIC.md`](./RUBRIC.md), and the hook denies the command when it finds anything that helps a stranger map the user's networks. The same check runs by hand with this skill. The guard covers only `~/.claude` and its worktrees.

## Commands it refuses to read

The guard denies a publishing command whose text it cannot read. The denial says so and asks for the command to be fixed and run again:

| Shape | Use instead |
| --- | --- |
| A title or body filled at run time (`$VAR`, `$(cat file)`) | The text itself, a quoted here-document, or `--body-file` |
| A body piped or redirected to `--body-file -` | A quoted here-document, or a file path |
| A path holding a variable the hook's environment lacks | A literal path |
| A body file that does not exist | The path of the file as it is now |
| An option whose value is an expression in parentheses (`--body (...)`) | The text itself, or a file path |
| A body file behind a command that may change it (a redirect, a copy, a variable assignment) | Write the file in its own command first. Only `cd`, plain reads and `git add`/`status`/`diff`/`log`/`fetch`/`commit`/`push` may come before |

A reviewer that cannot start is a different denial: it names what it looked for and how to run the check by hand.

## Ground rules

1. **A block is final.** Fix the text. Never reword a line only to slip past the check, and never look for another way to commit or push.
2. **Move detail, do not delete it.** The detail goes to `Personal-Vault/<World>/Architecture/`, and the public file keeps a role word or a one-line pointer (`rules/sensitive-architecture.md`).
3. **Report what the check printed.** Quote its last line. Do not say the work is clean without it.
4. **Never copy a Vault note into a public place** while moving detail.

## Execution Steps

### Step 1 — Run the check

```bash
uv run --script ~/.claude/skills/public-guard/scripts/public_guard.py scan
```

Add `--push` to check the commits not yet pushed. Run it from the repository or worktree you are working in.

### Step 2 — Fix what it found

Each finding names a file, a line and a category: diagram, product, location, access, host-state or secret. For each:

1. Write the detail into the matching Vault note, if it is worth keeping.
2. Replace the public line with a role word or a pointer.
3. Replace an example value with an invented one (`CVE-2026-0001`, `6.1.100`, `example.com`, `192.0.2.1`).

Then run Step 1 again. Repeat until it prints that nothing is left to move.

### Step 3 — Say what you checked

Give the last line of the output, and list what you moved to the Vault and where.

## Registering the hook

`public_guard.py register` adds the hook to `~/.claude/settings.json`, replacing an earlier entry. `/setup` reports when it is missing.
