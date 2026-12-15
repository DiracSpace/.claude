# Examples — safe-install

`/safe-install [package[@version] ...] [--dev]`

Leave the packages out to install what `package.json` already lists. Versions published in the last 7 days, known malware and high or critical CVEs are blocked before anything is installed.

| Invocation | Effect |
| --- | --- |
| `/safe-install` | Resolves `package.json`, checks `pnpm-lock.yaml`, installs from the frozen lockfile |
| `/safe-install zod` | Adds the newest `zod` that is old enough, after the check passes |
| `/safe-install vitest --dev` | Adds `vitest` as a dev dependency |
| `/safe-install lodash@4.17.20` | Blocked: two high CVEs. The skill suggests 4.17.21 or later |

**Refuses:** to bypass malware; to bypass anything else unless the user asks for that package; to install when no advisory database answers.

## A passing run

```
> /safe-install zod

pnpm add zod --lockfile-only
  hook: pnpm-lock.yaml passed the package check.
pnpm install --frozen-lockfile

Added zod 3.23.8. The check read 1 package through cve.now; no findings.
```

## A blocked run

```
> /safe-install some-lib

pnpm add some-lib --lockfile-only
  hook: BLOCKED: 1 package version.

          some-dep 2.4.0  too new  ->  same version, from 2026-12-17

        Ways out:
          1. Ignore (this branch only): /safe-install-ignore npm:some-dep@2.4.0
          2. Wait: 1 clears by itself by 2026-12-17.

Recommendation: wait until the 17th, or type the ignore line above. To undo the resolve first:
git checkout -- package.json pnpm-lock.yaml
```

## Bypasses (the user's call only)

```bash
# once, for this lockfile
uv run --script $HOME/.claude/skills/safe-install/scripts/package_guard.py check pnpm-lock.yaml --allow npm:some-dep@2.4.0

# for good: your own packages skip the cooldown
uv run --script $HOME/.claude/skills/safe-install/scripts/package_guard.py trust npm "@me/*" --reason "my own packages"

# a private feed: never sent to any database, never checked
uv run --script $HOME/.claude/skills/safe-install/scripts/package_guard.py trust npm "@work/*" --reason "company feed" --private
```

## Other ecosystems (through the hook)

| Command | Hook |
| --- | --- |
| `uv add httpx` | Denied: run `uv add httpx --no-sync`, then `uv sync --locked` |
| `uv sync --locked` | Runs when `uv.lock` has a fresh stamp, or passes a check now |
| `uvx ruff check` | Denied: pin it, e.g. `uvx ruff@0.6.0 check` |
| `dart pub add http` | Runs, then `pubspec.lock` is checked; a block means reverting before any build |
| `dotnet restore` | Runs, then every `obj/project.assets.json` is checked |
| `uv run pytest`, `dotnet test` | Malware-only check of the lockfile, at most once a day; CVEs and too-new versions don't stop them |
| `Install-Module Pester` | Denied: add `-RequiredVersion 5.6.1`; that version's age is then checked |
