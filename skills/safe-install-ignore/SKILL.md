---
name: safe-install-ignore
description: Ignores the named blocked package versions for this branch, so the build can run. Typed by the user only, because the typing is the consent.
argument-hint: "<ecosystem:name@version> ... | --all"
disable-model-invocation: true
allowed-tools: Bash(uv run --script *unblock.py ignore *)
---

The package hook only accepts an ignore the user's own message asks for. A slash command the user types is that message, so this skill is the one-step ignore: the command and the exact versions are the consent. [`unblock.py ignore`](../safe-install/scripts/unblock.py) does the work.

## Ground rules

1. **Run once, for what the user typed.** Pass the arguments through unchanged. Never add versions, and never turn a list into `--all`.
2. **No arguments means nothing ignored.** Say to run `/safe-install-unblock` for the line to type.
3. **Malware is never ignored.** The script refuses it; report that and stop.

## Execution Steps

### Step 1 — Ignore

```bash
uv run --script $HOME/.claude/skills/safe-install/scripts/unblock.py ignore $ARGUMENTS
```

It re-runs the last check with `--allow` for exactly those versions, once per lockfile the last check read. A passing lockfile gets a fresh stamp, so the hook lets the build through.

### Step 2 — Report

- **Passed:** say `Ignored {n}. Continuing.` and carry on with the work the user was blocked on.
- **Still blocked:** print the script's report as it is. Do not ignore anything else.
- **Refused:** print the script's line. It says what was wrong: a version not in the last check, malware, or a check too old to act on.
