# Global Claude Code Instructions

## How this configuration works

It has three layers, each with one job:

1. **Global instructions**, this file and `rules/`: how I want you to work, in every repository.
2. **World bootstrap**: at session start, a hook prints a **World bootstrap** block. It names the world (EdWire, Constelutions or personal), gives the absolute paths of its public docs and private Vault notes, and lists the repository's own `CONTEXT.md` and ADRs. Read what it names before your first plan, investigation or question to me, in plan mode too. `/repo-world brief` prints it again.
3. **Task execution**: `rules/how-to-investigate.md` and the world's components rule say how to investigate, plan and implement from those sources.

The Vault (`Personal-Vault/<World>/Architecture/`) is the authority on architecture. This repository only teaches you how to find and apply it.

**This repository is public.** Treat that as known; do not check it. Before every commit, push or pull request text, read the diff and the message against `rules/sensitive-architecture.md`: no diagrams or maps of how a world is built, no names or versions of what runs there, no hosts, ports or addresses, no access or secret mechanics, no host state, no secret values. Examples and tests use invented values. Detail goes to the Vault, and the public file keeps a pointer.

**If your context has no World bootstrap block at session start, the machine setup has not run: tell me to run `/setup` before you start the task.** When the block lists setup gaps, raise them first, as it says.

## Python

Use [uv](https://docs.astral.sh/uv/) for everything Python. Never call `pip`, `python -m venv` or a bare `python`.

- Sync the environment: `uv sync --locked` (the package install gate denies a bare `uv sync`; see `rules/package-installs.md`)
- Run a script: `uv run path/to/script.py`
- Add a dependency: `uv add <pkg>`; a dev-only one: `uv add --dev <pkg>`
- Lint, format and type-check: `uv run ruff check --fix`, `uv run ruff format`, `uv run ty check`
- Test: `uv run pytest`

A script that must run outside this project declares its own dependencies inline (PEP 723) and runs with `uv run --script`. Its `requires-python` is `>=3.14`, the same as ruff's `target-version`: `ruff format` rewrites `except (A, B):` to the form that only Python 3.14 accepts, so a lower floor ships a syntax error.
