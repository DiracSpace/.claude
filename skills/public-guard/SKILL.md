---
name: public-guard
description: Checks what is about to become public in the ~/.claude repository for anything that shows how the user's worlds are built, and runs automatically before every commit, push and pull request text there. Use before committing or pushing in this repository, when the hook blocked a command, or to check the work by hand.
argument-hint: "[--push]"
allowed-tools: Read Edit Bash(uv run --script *public_guard.py scan*)
---

This repository is public. A hook, [`scripts/public_guard.py`](./scripts/public_guard.py), reads what a `git commit`, `git push` or `gh pr/issue create|edit|comment` would publish. A fresh model review follows [`RUBRIC.md`](./RUBRIC.md), and the hook denies the command when it finds anything that helps a stranger map the user's networks. The same check runs by hand with this skill. The guard covers only `~/.claude` and its worktrees.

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
