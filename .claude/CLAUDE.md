## Layout

This repository is the personal `~/.claude` directory. Only configuration is tracked; Claude Code's runtime state is gitignored.

```
skills/<skill-name>/           one directory per personal skill, holding a SKILL.md
.claude/skills/<skill-name>/   skills that only make sense inside this repository
rules/                         rules loaded into every session
.claude-plugin/                the plugin marketplace manifest
dotnet/                        the dotnet plugin: skills/, scripts/ shared by its skills
```

## The dotnet plugin is synced

`dotnet/` is a de-branded copy of skills maintained elsewhere. Never edit it by hand: run the `skills-update` skill (`.claude/skills/skills-update/`) with the source plugin's path, and fix a wrong result in its `build_scrub_rules`. Ruff and ty skip `dotnet/`; pytest does not.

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
