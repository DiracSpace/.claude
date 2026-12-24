# Workspaces

The user works in three separate worlds. Before investigating code, work out which one the current task belongs to, because each has its own architecture docs and vocabulary.

| World | Folder | Git remote owner | GitHub account / SSH alias | Docs |
| --- | --- | --- | --- | --- |
| **Work** (EdWire / EdGraph) | `<root>/edwire/` | EdGraph-Private, EdGraph-OSS, EdWire, the EdWire Azure DevOps organization | `edg-jayson` / `github-edwire` | `docs/edwire/` |
| **Startup** (Constelutions, extra income) | `<root>/constelutions/` | Constelutions | `github-diracspace` | `docs/constelutions/` |
| **Personal** | `<root>/personal/` | DiracSpace | `diracspace` / `github-diracspace` | `docs/personal/` |
| **Vault** (private notes, scripts, hours) | `<root>/Personal-Vault/` | DiracSpace/Personal-Vault | `github-diracspace` | — |

`<root>` is the workspace root, `$CLAUDE_WORKSPACE_ROOT`, set per machine by `/setup` in `~/.claude/settings.json` (`env`). It defaults to `~/Documents`. The SessionStart hook resolves it and prints absolute paths, so use those.

Beside the worlds, `<root>/dumps/` holds database dumps and log files for debugging, from any world. It is not a repository and nothing in it is committed. The user's own files sit at its top; Claude's log exports sit in `dumps/remote-env/` and are deleted once the issue is resolved.

Older clones may still sit directly under the root, or in folders such as `projects/` or `edwire-backup/`. Judge those by their remote, not their folder.

## How to decide

1. **Repository config.** `claude.world` in the repository's local git config wins over everything below. The SessionStart hook shows it in its World bootstrap block. Without the hook, run `git config --get claude.world` and suggest `/setup`. See `repo-config.md`.
2. **Folder.** If the working directory is under one of the folders above, that is the world.
3. **Remote owner.** Otherwise run `git remote get-url origin` and match the owner column. The SSH alias alone is not enough: Constelutions repos also push through `github-diracspace`.
4. **Ask.** If neither settles it, or the task spans worlds, ask with AskUserQuestion. Never borrow one world's architecture or vocabulary to explain another.

When steps 2–4 decide the world of a repository that has no `claude.world`, offer `/repo-world <world>` so the next session knows it from step 1.

## Where the docs are

The World bootstrap block at session start lists them with absolute paths. They are:

- **Public docs:** `~/.claude/docs/<world>/architecture/`. This config repository is cloned as `~/.claude`, so its `docs/` folder is already there. They are read on demand, never auto-loaded.
- **Private Vault notes:** `<root>/Personal-Vault/<World>/Architecture/`, the authority. See below.

Open `overview.md` and `ubiquitous-language.md` for the world before answering architecture questions or planning, the Vault copy first. Read the other files there when the task touches their topic.

Component kinds: for EdWire read `rules/edwire/components.md`. For the Startup world read `rules/startup/components.md`.

**Private detail** (hosting, security, per-service specifics, names that must not be public) lives in the Vault: `Personal-Vault/<World>/Architecture/` (`EdWire/` or `Constelutions/`). The Vault is `<root>/Personal-Vault/`, next to the world folders. Always check it when a task needs in-depth architecture specifics, and read it when it exists. `sensitive-architecture.md` says what must never go in a public file. Never copy Vault contents into a public repository, a commit message or a pull request.
