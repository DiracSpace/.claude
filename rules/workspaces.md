# Workspaces

The user works in three separate worlds. Before investigating code, work out which one the current task belongs to, because each has its own architecture docs and vocabulary.

| World | Folder | Git remote owner | GitHub account / SSH alias | Docs |
| --- | --- | --- | --- | --- |
| **Work** (EdWire / EdGraph) | `Documents/edwire/` | EdGraph-Private, EdGraph-OSS, EdWire, the EdWire Azure DevOps organization | `edg-jayson` / `github-edwire` | `docs/edwire/` |
| **Startup** (Constelutions, extra income) | `Documents/constelutions/` | Constelutions | `github-diracspace` | `docs/constelutions/` |
| **Personal** | `Documents/personal/` | DiracSpace | `diracspace` / `github-diracspace` | `docs/personal/` |
| **Vault** (private notes, scripts, hours) | `Documents/Personal-Vault/` | DiracSpace/Personal-Vault | `github-diracspace` | — |

Older clones may still sit directly under `Documents/`, `Documents/projects/` or `Documents/edwire-backup/`. Judge those by their remote, not their folder.

## How to decide

1. **Repository config.** `claude.world` in the repository's local git config wins over everything below. The SessionStart hook shows it; without the hook, run `git config --get claude.world`. See `repo-config.md`.
2. **Folder.** If the working directory is under one of the folders above, that is the world.
3. **Remote owner.** Otherwise run `git remote get-url origin` and match the owner column. The SSH alias alone is not enough: Constelutions repos also push through `github-diracspace`.
4. **Ask.** If neither settles it, or the task spans worlds, ask with AskUserQuestion. Never borrow one world's architecture or vocabulary to explain another.

When steps 2–4 decide the world of a repository that has no `claude.world`, offer `/repo-world <world>` so the next session knows it from step 1.

## Where the docs are

`docs/<world>/architecture/` in this config repo. After `claude-sync` they are mirrored, not auto-loaded, at:

- `~/.claude/external/DiracSpace/.claude/docs/<world>/architecture/`

Open `overview.md` and `ubiquitous-language.md` for the world before answering architecture questions. Read the other files there when the task touches their topic.

Component kinds: for EdWire read `rules/edwire/components.md`. For the Startup world read `rules/startup/components.md`.

**Private detail** (hosting, security, per-service specifics, names that must not be public) lives in the Vault: `Personal-Vault/<World>/Architecture/` (`EdWire/` or `Constelutions/`). The Vault is the folder named `Personal-Vault` next to the world folders, for example `~/Proyectos/Personal-Vault/` on this machine. Always check it when a task needs in-depth architecture specifics, and read it when it exists. `sensitive-architecture.md` says what must never go in a public file. Never copy Vault contents into a public repository, a commit message or a pull request.
