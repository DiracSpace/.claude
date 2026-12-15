---
name: safe-install-unblock
description: Shows why the package hook blocked a restore, build or install, with the safe version for each package and three ways out (bump, ignore, wait). Use when the hook blocked something, or the user asks why packages are blocked or how to get unblocked.
allowed-tools: Read Edit Bash(uv run --script *unblock.py plan *)
---

The package hook saves every blocked check in `~/.package-guard/last-verdict.json`, with a short report: one line per package version, then up to three ways out. [`unblock.py plan`](../safe-install/scripts/unblock.py) prints that report. The user wants it short, so this skill shows it and stops.

## Ground rules

1. **Never ignore on the user's behalf.** Only the user's own `/safe-install-ignore` does. Do not run `--allow`, `trust` or `unblock.py ignore`.
2. **Malware ends the plan.** Say which package, say to revert the change that brought it in, and stop.
3. **Add nothing to the report.** No recap of the findings, no tour of the advisories.

## Execution Steps

### Step 1 — Print the report

```bash
uv run --script $HOME/.claude/skills/safe-install/scripts/unblock.py plan
```

Show it exactly as printed. When it says the check is too old, run the restore again and read it again.

### Step 2 — Recommend one way out

Add one line, `Recommendation: …`, choosing in this order:

1. **Bump**, when every package has a version shown. Make the bumps, restore again, and say what changed.
2. **Wait**, when all that is left clears within a day or two.
3. **Ignore**, when the rest are old pins already in main. Point at the `/safe-install-ignore` line in the report.

A bump to a new major version can break the build. Say so in a few words, and name the tests that would show it.
