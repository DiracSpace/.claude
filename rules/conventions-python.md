---
paths:
  - "**/*.py"
  - "**/pyproject.toml"
---

# Python conventions

These apply to every Python change in this repository, after the uv rules in the global `CLAUDE.md`. They are synced from AlexCR97/.claude and are read only when Python is in play.

Before writing or reviewing such code in this session, read this file once with the Read tool, and apply it:

- `~/.claude/external/AlexCR97/.claude/rules/python-conventions.md`

They are referenced, never `@`-imported: an import is expanded at startup whatever this rule's `paths` say, which would put thousands of lines into every session. The path is the claude-sync mirror; `/setup` keeps the activated copy under `rules/external/` out of every session.
