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
| `finance` | `finance-define-goal`, `finance-pick-candidates`, `finance-research-candidate`, `finance-project-growth`, `finance-write-plan`, `finance-checkpoint`, `finance-import-holdings`, `finance-fetch-rates`, `finance-scan-events`, `finance-register-source`, `finance-next-step` |

```claude
/plugin marketplace add DiracSpace/.claude
/plugin install dotnet@diracspace
/plugin install finance@diracspace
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
