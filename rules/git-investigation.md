# Git investigation

Git history explains how the code got here. It does not tell you what the code does now. Start from current behavior (`how-to-investigate.md`, step 3) and use history only to answer *why*, *since when* or *who decided*.

- **Scope it to what you found.** Search history for the specific file, symbol or string you located in the current code. Don't browse logs at random.
  - `git log -L :<Symbol>:<file>` for one function's history.
  - `git log -S '<string>' -- <path>` for when a string appeared or vanished.
  - `git log --follow -- <file>` across renames.
  - `git blame -w -C <file>` for the line-level origin, ignoring whitespace and moves.
- **Name the branch.** State which branch or ref you read. Release branches, `development` and `main` can differ.
- **Name the repo.** Several repositories share history-shaped names: protos are copied into each consumer, and packages live in their own repository. Say which repository a commit belongs to.
- **Old commits are not current behavior.** A commit message describes intent at that time. Confirm against the current code before you repeat it as fact.
