# .claude

Personal Claude Code configuration: skills, rules and the Python scripts behind them.

## Setup

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/). uv installs the Python version pinned in `.python-version` on demand.

```bash
git clone git@github.com:DiracSpace/.claude.git ~/.claude
cd ~/.claude
uv sync
```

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

## Plugins

`.claude-plugin/marketplace.json` is the plugin marketplace manifest.

| Plugin   | Skills                                                          |
| -------- | --------------------------------------------------------------- |
| `dotnet` | `cpm-setup`, `dotnet-analysis-setup`, `dotnet-analysis-fix`     |

```claude
/plugin marketplace add DiracSpace/.claude
/plugin install dotnet@diracspace
```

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
