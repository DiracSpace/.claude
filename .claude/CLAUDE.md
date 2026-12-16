## Layout

This repository is the personal `~/.claude` directory. Only configuration is tracked; Claude Code's runtime state is gitignored.

```
skills/<skill-name>/           one directory per personal skill, holding a SKILL.md (safe-install, repo-world, setup: scripts/ and tests/ beside it)
.claude/skills/<skill-name>/   skills that only make sense inside this repository
rules/                         rules loaded into every session
.claude-plugin/                the plugin marketplace manifest
dotnet/                        the dotnet plugin: skills/, scripts/ shared by its skills
finance/                       the finance plugin: skills/, guidelines/ shared by its skills
```

## Synced external content is not tracked

`claude-sync` copies other repositories' rules and skills into `external/`, `rules/external/` and some `skills/<folder>/`. Never commit them. Git ignores them through `.gitignore` and through marker `.gitignore` files that `claude-sync` writes. Only the manifest `claude-sync.yaml` is tracked. A new untracked skill folder in `git status` means the marker is missing: run `claude-sync resolve`.

## The dotnet plugin is synced

`dotnet/` is a de-branded copy of skills maintained elsewhere. Never edit it by hand: run the `skills-update` skill (`.claude/skills/skills-update/`) with the source plugin's path, and fix a wrong result in its `build_scrub_rules`. Ruff and ty skip `dotnet/`; pytest does not.

## The finance plugin

`finance/` is written here, not synced. Its skills run as a loop (`finance-define-goal`, `finance-pick-candidates`, `finance-research-candidate`, `finance-project-growth`, `finance-write-plan`, `finance-checkpoint`, plus `finance-import-holdings`, which feeds the checkpoint, `finance-fetch-rates`, which writes the official rates the plan uses, `finance-scan-events`, which gathers world-event context for the research, and `finance-register-source`, which registers an issuer's official site and the documents downloaded from it for the research to read first, and `finance-next-step`, the guide that reads the store, gives one next step, checks a planned purchase and keeps its place in `NEXT.md`) over the store `~/.finance/`. A rule shared by skills lives in `finance/guidelines/`, never in a skill. The store holds personal figures, and broker statements hold account numbers: never copy either into this repository.

## Python scripts

Scripts that back a skill live in that skill's directory and run through uv: `uv run skills/<skill-name>/<script>.py`. A script a skill ships for other repositories runs as `uv run --no-project <script>.py`, so the target repository's own `pyproject.toml` is never read or modified. `pyproject.toml` is the single project file; the environment is a virtual project (`package = false`), so there is nothing to build or install. See the root `CLAUDE.md` for the commands.

Before finishing a change to Python code, run `uv run ruff check --fix`, `uv run ruff format`, `uv run ty check` and `uv run pytest`.

## Worktrees

Create every worktree under `.claude/worktrees/`, where `claude --worktree` and subagent isolation already put theirs. Name the directory after the branch, with each `/` replaced by `-`:

```bash
git worktree add .claude/worktrees/feat-login -b feat/login
```

`.worktrees/` is for tools other than Claude Code. Never create a worktree anywhere else in the repository. Both directories are gitignored.

A new worktree holds only tracked files. `claude --worktree` copies the gitignored files that `.worktreeinclude` lists; after a manual `git worktree add`, copy them yourself.

## Plugin versions

Every pull request that changes a plugin bumps `version` in that plugin's `.claude-plugin/plugin.json`. Users only receive an update when the version changes, so an unbumped change never reaches them.

- **What counts as a change.** Any file under the plugin directory: a skill (`skills/<name>/`), a script, a guideline, a template or the manifest's description. Changes to tests only, or outside the plugin, need no bump.
- **One bump per plugin per pull request**, in the pull request, never per commit. Bump each plugin the pull request touches, and no other.
- **Which part moves**, following semantic versioning:

  | Part  | When                                                                                                                                                |
  | ----- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
  | Major | A skill is removed or renamed, an argument is removed or changes meaning, or a file a skill writes changes shape (a store file, a generated marker) |
  | Minor | A skill is added, or an existing skill gains an argument, a step or an output                                                                       |
  | Patch | A fix, a wording or documentation change, or a refactor with no change in behavior                                                                  |

  When one pull request holds several kinds of change, apply the largest.
- **Before 1.0.0** a breaking change bumps the minor part and a new skill bumps the patch part, as semantic versioning allows for initial development.
- **A new plugin starts at `0.1.0`** and is not bumped again until a pull request after the one that adds it.
- **Check before opening the pull request.** List the plugins the branch touches, and compare each version with the base branch:

  ```bash
  git diff --name-only origin/main...HEAD
  git diff origin/main...HEAD -- <plugin>/.claude-plugin/plugin.json
  ```

  A plugin directory in the first list with no `version` line in the second is missing its bump.
- **A sync is a change.** A `skills-update` run that changes `dotnet/` needs the bump too, sized by the largest change it brought in.
- `plugin.json` is the only place a version lives. `marketplace.json` carries none, so never add one there: two copies drift.
