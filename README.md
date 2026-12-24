# .claude

Personal Claude Code configuration: skills, rules and the Python scripts behind them.

## Architecture rules and docs

These teach Claude how I work, so it stops mixing up worlds, components and words:

- **Which world it's in:** work (EdWire), startup (Constelutions) or personal.
- **Which component a file belongs to.** An HttpAggregator is not the gRPC Service behind it, even when both handle the same operation.
- **How to investigate.** Current code and configuration first, git history last.
- **Which words mean what.** Claude asks when I use an ambiguous term, and tells me the canonical one.

This repository is public, so these files hold patterns and folder names only. Detailed and sensitive notes live in my private `Personal-Vault`.

This repository is cloned as `~/.claude` itself, so everything below is live in the next session:

| Path | What |
| --- | --- |
| `CLAUDE.md` | Global instructions: how the three layers (global, world bootstrap, task execution) fit together |
| `rules/` | Short instructions loaded in every session (table below); `conventions-*.md` load only with matching code |
| `skills/` | Personal skills, such as `setup`, `repo-world` and `safe-install` |
| `docs/<world>/architecture/` | Public architecture overviews and glossaries, read on demand |
| `agents/` | Subagent definitions with "use when" triggers |

### World bootstrap

At session start, the `repo-world` SessionStart hook prints a **World bootstrap** block: the repository's world, the absolute paths of the world's public docs and private Vault notes (one line per note), the repository's `CONTEXT.md` and ADRs, and the order to read them in. When the repository or the machine is not fully set up, it shows a warning at startup, and Claude offers `/repo-world` or `/setup` in its first reply. A SubagentStart hook gives every subagent the same map in about ten lines. `/repo-world brief` prints the block again.

| Rule | Teaches |
| --- | --- |
| `workspaces.md` | Repository config, folder or git remote → world; ask when unclear; where the docs and private notes are |
| `repo-config.md` | The `claude.*` keys in each clone's local git config, and how `gh`, tickets and commits use them |
| `how-to-investigate.md` | World → component → code → configuration → data → git history last |
| `git-investigation.md` | Scoped history searches, only after current behavior is known |
| `terminology.md` | Ask on ambiguous terms, restate loose ones, propose new glossary entries |
| `delegation.md` | Which subagent and model to use, so reading stays cheap |
| `edwire/components.md` | Application vs HttpAggregator vs gRPC Service vs Package vs Job vs Infra |
| `startup/components.md` | Product Frontend vs Proxy vs Backend API vs Jobs vs Website vs Relay vs Platform Service vs SDK vs Infra (Startup world) |
| `sensitive-architecture.md` | Never publish hosting, security or incident detail; it goes in `Personal-Vault/<World>/Architecture/` |
| `package-installs.md` | Resolve, check for malware, CVEs and too-new versions, then install from the frozen lockfile |
| `conventions-csharp.md`, `conventions-python.md`, `conventions-design.md` | Import the synced AlexCR97 conventions only when Claude touches matching code (`paths:` frontmatter) |

Rules and skills from other repositories, such as AlexCR97/.claude, arrive through `claude-sync` (its manifest is `claude-sync.yaml`). Content that `claude-sync` copies in from other repositories is ignored by git, so it never enters this history. The manifest `claude-sync.yaml` is tracked: another machine runs `claude-sync update` to get the same pinned content. The lock file is derived and ignored.

Rules load when a session starts. Start a new session, then run `/memory` to see the loaded rule files.

**Public-safety rule for `rules/` and `docs/`.** Allowed:

- component kinds and patterns;
- repository and folder names;
- where to look.

Never allowed:

- hostnames, URLs of deployed environments, environment values;
- secret names or values, tenant ids;
- customer or district names;
- known security gaps or ways around a security control.

Put those in `Personal-Vault/EdWire/Architecture/`.

## Workspace clone

`scripts/clone-workspace.ps1` (PowerShell 7) and `scripts/clone-workspace.sh` (bash 4.3+) clone Personal-Vault and every repository in its list into one folder per world. Setup, the list format, usage examples and troubleshooting are in [`scripts/README.md`](scripts/README.md).

```powershell
./scripts/clone-workspace.ps1 -WhatIf     # preview
./scripts/clone-workspace.ps1             # clone; existing folders are skipped
./scripts/clone-workspace.ps1 -ListFile .\my-repos.txt   # use another list
```

The list is read from `Personal-Vault/Workspace/repos.txt`, which stays private. Pass `-ListFile` (PowerShell) or `--list-file` (bash) to use another file; `scripts/repos.example.txt` shows the format.

Every listed folder, new or existing, gets its world, git identity, `gh` account and ticket context in its local git config (see [Repository world](#repository-world)). Only missing keys are set, so running the script again backfills the clones already on a machine. A key that holds another value is reported, never changed. Needs uv; without it the script warns and skips this step.

## Repository world

Each clone keeps its own facts in `.git/config` (`git config --local`), so they are never committed. A fresh machine with no global git identity can still commit, and each world commits as its own account.

| Key | Holds |
| --- | --- |
| `user.name`, `user.email` | The world's commit identity |
| `claude.world` | `edwire`, `constelutions`, `personal` or `vault` |
| `claude.github-account` | The account `gh` runs as in this repository |
| `claude.ticket-context` | `<namespace>[/<product>]` for the ticket-* skills |

The values come from `Personal-Vault/Workspace/worlds.env`, which stays private. `skills/repo-world/worlds.example.env` shows the variable names. A variable already in the environment wins over the file.

```claude
/repo-world setup          # once per machine: the SessionStart hook that shows the keys to Claude
/repo-world                # show this repository's keys; offer the detected world when one is missing
/repo-world constelutions  # preview, then write the missing keys after a yes
```

The rule `repo-config.md` says how Claude uses each key, and how to add one.

## Setup

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/). uv installs the Python version pinned in `.python-version` on demand.

```bash
git clone git@github.com:DiracSpace/.claude.git ~/.claude
cd ~/.claude
uv sync --locked
```

Then, in a Claude session, run `/setup`. It checks each piece a machine needs and fixes the gaps one at a time, asking first:

| Check | What it sets up |
| --- | --- |
| `claude-home` | `~/.claude` is the clone sessions load, in step with `origin/main`, with no second clone |
| `workspace-root` | `CLAUDE_WORKSPACE_ROOT` in `~/.claude/settings.json` (`env`): the folder holding the world folders and Personal-Vault (default `~/Documents`) |
| `worlds-file`, `vault-notes` | The private worlds file and the Vault's `Architecture/` notes exist (never read) |
| `world-hooks`, `install-gate` | The SessionStart and SubagentStart hooks, and the package install gate |
| `public-guard` | The [public guard](#public-guard) hook, on both the Bash and PowerShell tools |
| `conventions` | `claudeMdExcludes` keeps the large synced convention rules out of every session |
| `claude-sync`, `clones` | Synced content is active, and every clone has `claude.world` |

`/setup check` only reports. Running it again is always safe.

## Adding a skill

Create `skills/<skill-name>/SKILL.md`. A Python script the skill needs sits beside it and runs with `uv run skills/<skill-name>/<script>.py`; add dependencies to the project with `uv add <pkg>`.

## Development

```bash
uv run ruff check --fix   # lint
uv run ruff format        # format
uv run ty check           # type-check
uv run pytest             # test (includes the dotnet plugin)
```

Dependencies resolve to releases at least seven days old (`exclude-newer` in `pyproject.toml`).

## Safe installs

`skills/safe-install/` keeps packages that nobody has checked yet off this machine. Supply-chain malware usually ships as a fresh release of a trusted package, so a version is installed only when it is at least 7 days old, has no malware advisory and has no high or critical CVE. Advisories come from [cve.now](https://cve.now/agents.md), with [OSV](https://osv.dev) as fallback; publish dates come from each registry.

| Piece | What it does |
| --- | --- |
| `/safe-install [packages]` | pnpm flow: resolve with `--lockfile-only`, check, `pnpm install --frozen-lockfile` |
| `scripts/package_guard.py` | The checker: `check <lockfile>`, `check-package <eco> <name> <version>`, `trust` |
| `scripts/install_gate.py` | PreToolUse and PostToolUse hook: denies unsafe install commands, checks lockfiles after a resolve |
| `scripts/shell_command.py` | Reads a Bash or PowerShell command line, for the install gate and the [public guard](#public-guard) |
| `rules/package-installs.md` | The same process for uv, Dart, NuGet and PowerShell |

Lockfiles: `pnpm-lock.yaml`, `uv.lock`, `pubspec.lock`, `packages.lock.json`, `obj/project.assets.json`, `.config/dotnet-tools.json`. The policy and the packages you trust (your own, a private feed) live in `~/.package-guard/config.json`; see `scripts/store.py`. Malware is never bypassable.

`settings.json` is never committed: Claude Code writes to it, and it holds machine paths and plugin names. Each machine runs `package_guard.py setup` once. It registers the hook (keeping the rest of the file) and sets pnpm's own `minimumReleaseAge` from the same cooldown. It also merges the NuGet sources listed in `~/.package-guard/nuget-sources.json` (or the file named by `--nuget-sources`) into the user `nuget.config`, leaving the sources already there alone (one whose key exists with another URL is listed under `conflicts`, by key); `skills/safe-install/nuget-sources.example.json` shows the shape with placeholder values, and the real list stays outside this repository. Setup never writes a credential: a source may name the environment variable it reads its credential from (`credential_env`), and setup lists the sources whose variable is empty, by key only. Commands that restore packages as a side effect (`uv run`, `dotnet build`, `flutter run`...) get a malware-only check.

## Public guard

This repository is public. `skills/public-guard/` is a PreToolUse hook on the Bash and PowerShell tools that reviews what a commit, push, issue or pull request text would publish from this repository or its worktrees, and denies anything that shows how the worlds are built. Repositories under the account that owns `origin`, and the tools built from them, may be named. It also denies a command whose text it cannot read; `skills/public-guard/SKILL.md` lists those shapes and what to do instead.

Register it once per machine, and run the same check by hand with `scan` (add `--push` for the commits not yet pushed):

```bash
uv run --script ~/.claude/skills/public-guard/scripts/public_guard.py register
uv run --script ~/.claude/skills/public-guard/scripts/public_guard.py scan
```

Issues and pull requests start from the templates in `.github/`.

## Plugins

`.claude-plugin/marketplace.json` is the plugin marketplace manifest.

| Plugin   | Skills                                                          |
| -------- | --------------------------------------------------------------- |
| `dotnet` | `cpm-setup`, `dotnet-analysis-setup`, `dotnet-analysis-fix`     |
| `work` | `incident-investigate` (work repositories only) |
| `finance` | `finance-define-goal`, `finance-pick-candidates`, `finance-research-candidate`, `finance-project-growth`, `finance-write-plan`, `finance-checkpoint`, `finance-import-holdings`, `finance-fetch-rates`, `finance-scan-events`, `finance-register-source`, `finance-next-step` |

```claude
/plugin marketplace add DiracSpace/.claude
/plugin install dotnet@diracspace
/plugin install finance@diracspace
/plugin install work@diracspace
```

`work` holds skills for the EdWire / EdGraph platform. Each starts with a check that the repository is in the work world (`claude.world = edwire`, else the `Documents/edwire` folder, else an EdGraph or EdWire `origin` owner) and stops otherwise. Its skills are written here, not synced from another repository.

## Updating the dotnet plugin

`dotnet/` is copied from a source plugin with brand names replaced. Do not edit it by hand. In this repository run:

```claude
/skills-update <path-to-source-plugin> [skill-name]
```

It dry-runs, reports added, changed and removed files, and writes only after you approve. The scrub rules live in `build_scrub_rules` in `.claude/skills/skills-update/sync_skills.py`.

### Differences from the source plugin

The scrub renames what the skills generate, so a repository set up by the source plugin is not recognised by `dotnet-analysis-setup`:

| Source                                      | `dotnet` plugin                      |
| ------------------------------------------- | ------------------------------------ |
| `EdGraph.CodeAnalysis.props`                | `CodeAnalysis.props`                 |
| `edgraph-code-analysis` markers             | `code-analysis` markers              |
| `EdGraphAnalysisLevel`, `EdGraphCodeAnalysisDisabled`, `EdGraphNoWarnGeneratedFunctionsObsolete` | `CodeAnalysisLevel`, `CodeAnalysisDisabled`, `NoWarnGeneratedFunctionsObsolete` |

Before running the skill on such a repository, rename those names by hand, or the next apply adds a second props file and a second managed block.

## Finance plugin

A loop of small skills that reviews a portfolio and ends with a one-page plan. Data lives in `~/.finance/`, outside this repository.

```claude
/finance:finance-define-goal
/finance:finance-pick-candidates
/finance:finance-research-candidate <ticker>
/finance:finance-project-growth
/finance:finance-write-plan
/finance:finance-checkpoint
/finance:finance-import-holdings <file>
/finance:finance-fetch-rates [series]
/finance:finance-scan-events <topics> [regions]
/finance:finance-register-source <ticker> [site] [file]
/finance:finance-next-step [more | what you did | what you want to buy]
```

`finance-next-step` is the guide to start with each month. It reads the store, gives one next step in plain words, checks a planned purchase against your own limits and keeps its place in `~/.finance/NEXT.md`. Each other skill offers the next one when it finishes. The projection is a model with stated assumptions, not a forecast, and the skills never place orders. This is not personal financial advice.
