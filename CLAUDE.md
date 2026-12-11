# Global Claude Code Instructions

## Python

Use [uv](https://docs.astral.sh/uv/) for everything Python. Never call `pip`, `python -m venv` or a bare `python`.

- Sync the environment: `uv sync --locked` (the package install gate denies a bare `uv sync`; see `rules/package-installs.md`)
- Run a script: `uv run path/to/script.py`
- Add a dependency: `uv add <pkg>`; a dev-only one: `uv add --dev <pkg>`
- Lint, format and type-check: `uv run ruff check --fix`, `uv run ruff format`, `uv run ty check`
- Test: `uv run pytest`

A script that must run outside this project declares its own dependencies inline (PEP 723) and runs with `uv run --script`. Its `requires-python` is `>=3.14`, the same as ruff's `target-version`: `ruff format` rewrites `except (A, B):` to the form that only Python 3.14 accepts, so a lower floor ships a syntax error.

## Plugin versions

In this repository, every pull request that changes a plugin bumps `version` in that plugin's `.claude-plugin/plugin.json`. Users only receive an update when the version changes, so an unbumped change never reaches them.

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
