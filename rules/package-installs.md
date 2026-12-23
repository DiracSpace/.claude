# Package installs

Never install a package on this machine until the exact versions are known to be clean. Supply-chain malware usually arrives as a freshly published version and is caught days later. So a version is installed only when it is older than the cooldown (7 days by default), has no malware advisory, and has no high or critical CVE.

This covers JavaScript (pnpm, npm, yarn), Python (uv, pip, pipx), Dart and Flutter, NuGet, and PowerShell modules, whether global or per project.

## How

The checker is `uv run --script $HOME/.claude/skills/safe-install/scripts/package_guard.py` (below: `guard`). Its policy and the trusted packages live in `~/.package-guard/config.json`.

Resolve without installing, check, then install from the frozen lockfile:

| Ecosystem | Resolve | Check | Install |
| --- | --- | --- | --- |
| pnpm | `pnpm add <pkgs> --lockfile-only`, or `pnpm install --lockfile-only` | `guard check pnpm-lock.yaml` | `pnpm install --frozen-lockfile` |
| uv | `uv add <pkgs> --no-sync`, or `uv lock` | `guard check uv.lock` | `uv sync --locked` |
| Dart | `dart pub add <pkg>` or `dart pub get` (downloads, but runs no package code) | `guard check pubspec.lock` | build only after it passes |
| NuGet | `dotnet add package <id>` or `dotnet restore` (runs no package code) | `guard check <project>/obj/project.assets.json` | build only after it passes |
| One-off tools | pin it: `pnpm dlx x@1.2.3`, `uvx x@1.2.3`, `uv run --with x==1.2.3`, `pip install x==1.2.3`, `dotnet tool install x --version 1.2.3`, `dotnet new install X::1.2.3` | `guard check-package <ecosystem> <name> <version>` | run the pinned command |
| .NET local tools | pinned in `.config/dotnet-tools.json` | `guard check .config/dotnet-tools.json` | `dotnet tool restore` |
| PowerShell | pin it: `-RequiredVersion 1.2.3` | `guard check-package PSGallery <name> <version>` | `Install-Module <name> -RequiredVersion 1.2.3` |

- For pnpm, use the `safe-install` skill.
- JavaScript installs use pnpm only, never npm or yarn.
- When the `install_gate.py` hook is registered, it enforces this table: it denies the unsafe forms and runs the checks itself. When it denies a command, follow the reason it gives; never rephrase the command to slip past it.

## Bypasses

- **Malware is never bypassed.** Not by `--allow`, not by trust, not by installing another way.
- A too-new version, a CVE, an unknown publish date or a non-registry source (git, tarball, path) may be waived only when **the user's own message asks for that package**. A CVE is waived only once, with `--allow`; `trust` never waives one.
  - for one run: `guard check <lockfile> --allow <ecosystem>:<name>@<version>`;
  - for good: `guard trust <ecosystem> <name> --reason "<why>"`. `--private` is for a private feed that cannot be queried: the name is never sent anywhere and never checked.
- **A NuGet package on a private feed needs no trust.** The gate asks the feeds of the project's `nuget.config` for its age, and keeps a name the public registry does not know off the public advisory databases (the registry itself is asked for the name once to find out; only `--private` sends it nowhere), so it gets the cooldown but no malware or CVE check (the verdict says so). Run `guard setup` to merge the machine's NuGet sources first.
- **The hook's report names the way out.** It lists each blocked version with its fix, and its "Ignore" line is the command for the user to type: `/safe-install-ignore <versions>`. The user typing it is the message that asks for the waiver, so run it for nothing else and never type it for them. `/safe-install-unblock` shows the report again.
- Never add trust on your own judgement, and never edit `~/.package-guard/` by hand.

## When the check cannot run

When the checker exits 3 (no advisory database reachable), install nothing and tell the user. They may install by hand, outside Claude.

## Commands that restore packages as a side effect

`uv run`, `dotnet build/test/run/publish/pack`, `dart run/test/compile` and `flutter run/test/build` restore packages implicitly. The hook gives them a **malware-only** check of their lockfile, at most once a day per lockfile. A CVE or a too-new version never stops them, but malware does. A lockfile whose full check blocked (after `uv add --no-sync`, `uv lock`, `dotnet restore` or `dart pub get`) is denied outright until it is reverted or waived, so these commands never install what the check refused. Without a lockfile, `dotnet` and `dart` are told to restore first (`dotnet restore`, `dart pub get`), which runs the full check.

uv's `exclude-newer` setting and pnpm's `minimumReleaseAge` add the cooldown inside the tools themselves.

## Setting up a machine

`/setup` checks this with the rest of the machine setup. By hand: `guard setup`, once per machine. It registers the hook in `~/.claude/settings.json`, which is never committed, and leaves everything else in that file alone. It also sets pnpm's global `minimumReleaseAge` from `minimum_release_age_days`, and `minimumReleaseAgeExclude` from the trusted npm entries. Run it again after moving this repository, or after trusting an npm package.
