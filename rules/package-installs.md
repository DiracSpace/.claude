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
| One-off tools | pin it: `pnpm dlx x@1.2.3`, `uvx x@1.2.3`, `pip install x==1.2.3`, `dotnet tool install x --version 1.2.3` | `guard check-package <ecosystem> <name> <version>` | run the pinned command |
| PowerShell | pin it: `-RequiredVersion 1.2.3` | `guard check-package PSGallery <name> <version>` | `Install-Module <name> -RequiredVersion 1.2.3` |

- For pnpm, use the `safe-install` skill.
- JavaScript installs use pnpm only, never npm or yarn.
- When the `install_gate.py` hook is registered, it enforces this table: it denies the unsafe forms and runs the checks itself. When it denies a command, follow the reason it gives; never rephrase the command to slip past it.

## Bypasses

- **Malware is never bypassed.** Not by `--allow`, not by trust, not by installing another way.
- A too-new version, a CVE, an unknown publish date or a non-registry source (git, tarball, path) may be waived only when **the user's own message asks for that package**:
  - for one run: `guard check <lockfile> --allow <ecosystem>:<name>@<version>`;
  - for good: `guard trust <ecosystem> <name> --reason "<why>"`. `--private` is for a private feed: the name is never sent anywhere and never checked.
- Never add trust on your own judgement, and never edit `~/.package-guard/` by hand.

## When the check cannot run

When the checker exits 3 (no advisory database reachable), install nothing and tell the user. They may install by hand, outside Claude.

## Not gated by the hook

`uv run`, `dotnet build`, `dotnet test`, `dotnet run` and `flutter run` restore packages implicitly. Run them only in a project whose lockfile passed the check. uv's `exclude-newer` setting and pnpm's `minimumReleaseAge` add the same cooldown inside the tools themselves.
