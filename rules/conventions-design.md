---
paths:
  - "**/*.cs"
  - "**/*.py"
  - "**/*.dart"
  - "**/*.ts"
  - "**/*.vue"
  - "**/*.js"
---

# Design principles

These apply when designing, writing or reviewing code in any language. They are synced from AlexCR97/.claude and are read only when code is in play.

Before writing or reviewing such code in this session, read these files once with the Read tool, and apply them:

- `~/.claude/external/AlexCR97/.claude/rules/solid-principles.md`
- `~/.claude/external/AlexCR97/.claude/rules/domain-driven-design.md`
- `~/.claude/external/AlexCR97/.claude/rules/design-patterns.md`

They are referenced, never `@`-imported: an import is expanded at startup whatever this rule's `paths` say, which would put thousands of lines into every session. The path is the claude-sync mirror; `/setup` keeps the activated copy under `rules/external/` out of every session.
