---
name: safe-install
description: Installs pnpm dependencies safely. It resolves the lockfile without installing, checks every pinned version for malware, high or critical CVEs and releases younger than the cooldown (cve.now, with OSV as fallback), then installs from the frozen lockfile. Use whenever a JavaScript package is added, updated or installed. Its checker and hook also guard uv, Dart, NuGet and PowerShell installs.
argument-hint: "[package[@version] ...] [--dev]"
allowed-tools: Read Glob Bash(uv run --script *package_guard.py check *) Bash(uv run --script *package_guard.py check-package *) Bash(pnpm *)
---

This skill adds or installs pnpm packages without running code from a package nobody has checked yet. Supply-chain malware usually arrives as a freshly published version of a trusted package and is caught days later. So the skill installs only versions that are old enough, free of known malware and free of serious CVEs. [`scripts/package_guard.py`](./scripts/package_guard.py) owns every decision; this file says what to run and what to report.

End state: the requested packages are in `package.json` and `pnpm-lock.yaml`, and installed in `node_modules`, and every version in the lockfile passed the check. Or nothing was installed, and the user knows exactly which version blocked and why.

The checker's API calls are in [`API-REFERENCE.md`](./API-REFERENCE.md). The rule `package-installs.md` covers the other ecosystems. The hook [`scripts/install_gate.py`](./scripts/install_gate.py) enforces both. `/setup` registers it, and Step 0 covers a machine where it is missing.

## Parameters

- **`[package[@version] ...]`**: the packages to add. Leave them out to install what `package.json` already lists.
- **`[--dev]`**: add them as dev dependencies (`-D`).

## Ground rules

1. **Resolve, check, then install.** Never run a pnpm command that downloads and installs in one step: no bare `pnpm install` or `pnpm add`. Resolve with `--lockfile-only`, check, then run `pnpm install --frozen-lockfile`.
2. **Malware is final.** Never bypass a malware finding, never offer to, and never edit around it.
3. **Bypasses belong to the user.** Pass `--allow` or run `trust` only when the user's own message asks for that exact package. Never suggest trust to make a check pass faster.
4. **Fail closed.** When the checker exits 3 (no advisory database reachable), install nothing. Say so; the user may install by hand outside Claude.
5. **Never edit `~/.package-guard/`, the stamps or the caches by hand.**
6. **Lifecycle scripts stay off.** pnpm does not run dependencies' install scripts unless they are approved. Never approve builds for a package the check did not pass.

## Execution Steps

### Step 0 — One-time setup (only when missing)

Do this only when `~/.claude/settings.json` has no `install_gate.py` hook, or `pnpm config get minimumReleaseAge --location global` prints `undefined`. On a machine that is new altogether, suggest `/setup`, which checks this along with the rest. Otherwise ask first, because it changes global configuration:

```bash
uv run --script $HOME/.claude/skills/safe-install/scripts/package_guard.py setup
```

It registers the hook as both PreToolUse and PostToolUse on `Bash|PowerShell`, replacing any earlier install_gate entry and keeping everything else in the file. It also sets pnpm's `minimumReleaseAge` to the cooldown in minutes, and `minimumReleaseAgeExclude` to the trusted npm entries, so pnpm picks older versions itself. It merges the sources of `~/.package-guard/nuget-sources.json` (or `--nuget-sources`) into the user `nuget.config`, so private NuGet feeds can be asked for a package's age; `nuget-sources.example.json` shows the shape, and the real list stays out of this repository. Run it again after trusting an npm package.

### Step 1 — Find the project

Find the nearest `pnpm-workspace.yaml` or `package.json` from the working directory. With no `package.json`, stop and say so: this skill does not create projects.

### Step 2 — Resolve without installing

```bash
pnpm add {packages} [-D] --lockfile-only
```

With no packages, run `pnpm install --lockfile-only`. This fetches package metadata only: nothing is downloaded into `node_modules`, and no package code runs.

### Step 3 — Check

With the hook registered, its PostToolUse check has already run on `pnpm-lock.yaml`, and its verdict is in the tool result. Otherwise run the check yourself:

```bash
uv run --script $HOME/.claude/skills/safe-install/scripts/package_guard.py check pnpm-lock.yaml
```

| Exit | Meaning | Do |
| --- | --- | --- |
| 0 | Passed; the lockfile is stamped | Step 4 |
| 1 | Blocked | Step 3a |
| 2 | Bad input | Report the `error:` line and stop |
| 3 | No advisory database reachable | Install nothing; report it; stop |

### Step 3a — When the check blocks

The hook's report is already grouped (malware, vulnerable, too new, no publish date) and says each version once, with the day a too-new one clears. Do not retell it. The verdict is also saved in `~/.package-guard/last-verdict.json`; follow the `safe-install-unblock` skill for the plan: bump, ignore or wait, with one recommendation. Ignoring is the user's to do, by typing `/safe-install-ignore` with the versions.

Then ask whether to undo the resolve with `git checkout -- package.json pnpm-lock.yaml`.

Offer a bypass only for `vulnerabilities`, `too_new`, `unknown_age` and `unverifiable`, and only when the user asks. Two kinds:

- **once:** `package_guard.py check pnpm-lock.yaml --allow npm:{name}@{version}`. This is the only way to waive a CVE;
- **for good:** `package_guard.py trust npm {name} --reason "{the user's reason}" [--version {version}] [--expires YYYY-MM-DD]`. It waives `too_new`, `unknown_age` and `unverifiable`, never a CVE. A name pattern such as `@me/*` covers the user's own packages; a pattern that starts with a wildcard is refused. Add `--private` for packages from a private feed: they are never sent anywhere, and never checked.

`trust` and `setup` are not in this skill's allowed tools on purpose: each asks for permission, so the user sees the exact command before a check is switched off.

### Step 4 — Install from the frozen lockfile

```bash
pnpm install --frozen-lockfile
```

The hook lets this through only while the lockfile's stamp is fresh (24 hours by default). It re-checks an expired stamp itself.

### Step 5 — Report

Say what was added and at which versions. Give the verdict: the sources used and the number of packages checked. List any warnings: medium or low CVEs, and waived checks with who waived them.
