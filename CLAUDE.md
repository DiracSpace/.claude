# Global Claude Code Instructions

## Python

Use [uv](https://docs.astral.sh/uv/) for everything Python. Never call `pip`, `python -m venv` or a bare `python`.

- Sync the environment: `uv sync`
- Run a script: `uv run path/to/script.py`
- Add a dependency: `uv add <pkg>`; a dev-only one: `uv add --dev <pkg>`
- Lint, format and type-check: `uv run ruff check --fix`, `uv run ruff format`, `uv run ty check`
- Test: `uv run pytest`

A script that must run outside this project declares its own dependencies inline (PEP 723) and runs with `uv run --script`.
