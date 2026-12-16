---
paths:
  - "**/*.cs"
  - "**/*.csproj"
---

# C# conventions

These apply to every C# change in this repository. A repository's `.editorconfig` and analyzers outrank them, and an existing file with its own consistent style keeps it. They are synced from AlexCR97/.claude and are read only when C# is in play.

Before writing or reviewing such code in this session, read this file once with the Read tool, and apply it:

- `~/.claude/external/AlexCR97/.claude/rules/csharp-conventions.md`

They are referenced, never `@`-imported: an import is expanded at startup whatever this rule's `paths` say, which would put thousands of lines into every session. The path is the claude-sync mirror; `/setup` keeps the activated copy under `rules/external/` out of every session.
