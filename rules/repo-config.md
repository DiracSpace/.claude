# Repository config

Each clone keeps its own facts in its local git config (`git config --local`, stored in `.git/config` and never committed). The `repo-world` skill writes them from the private worlds file, `<root>/Personal-Vault/Workspace/worlds.env`, where `<root>` is `$CLAUDE_WORKSPACE_ROOT` (`workspaces.md`). The clone scripts write them too. The SessionStart hook prints them at the start of each session, and warns the user when the repository is missing any of them. Without the hook, read them with `git config --get-regexp '^claude\.'` and suggest `/setup`.

| Key | Holds | Use it for |
| --- | --- | --- |
| `claude.world` | `edwire`, `constelutions`, `personal` or `vault` | The world, ahead of folder and remote (`workspaces.md`) |
| `claude.github-account` | A `gh` account, such as `DiracSpace` (optional) | Every `gh` call in this repository |
| `claude.ticket-context` | `<namespace>[/<product>]` (optional) | The ticket skills, when the session has no context of its own |
| `user.name`, `user.email` | The world's commit identity (required) | Commits |

## How to use them

- **gh.** The SessionStart and CwdChanged hooks export `GH_TOKEN` for the repository's account, so every `gh` call, including one a skill script makes, runs as it. "Repository not found" usually means the wrong account: check `gh api user --jq .login`. A call that targets another owner's repository (`gh -R <owner>/<repo>`) or follows a failure needs its own prefix: `GH_TOKEN=$(gh auth token --user <account>) gh ...` in bash, or `$env:GH_TOKEN = gh auth token --user <account>; gh ...` in PowerShell. When the hook says `gh` has no login for the account, ask the user to run the login command it names before the first `gh` call. Never `gh auth switch`: it changes the account for every shell on the machine.
- **Tickets.** With no context set for the session, pass `claude.ticket-context` to the ticket skills as `--context`, in their name for the world (below), and say so.
- **Two names, one world.** The ticket skills can know a world by another name than the one `claude.world` holds. Both mean the same world, so this is never broken setup. Pass the ticket skills' name, understand the world name when the user or an existing setting uses it, and say which name you used. The worlds file holds the ticket skills' name in `<WORLD>_TICKET_CONTEXT`, and the SessionStart hook lists it before any skill runs. The pairs stay in that private file.
- **An old value.** A clone whose `claude.ticket-context` holds the world name is updated with `git config --local claude.ticket-context "<name>"`, after a yes; the SessionStart hook gives the exact command. `/repo-world` reports the difference as a conflict and never overwrites it. When the worlds file itself holds the world name, correct the file first: the hook takes the name from there.
- **Identity.** When a commit fails with `Author identity unknown`, or the hook says `user.email` does not come from the repository, run `/repo-world`. Never invent a name or email, and never write `--global`: one global identity is wrong for at least one world.
- **Writes ask first.** Setting any key shows the exact `git config --local` command and waits for a yes.

## Adding a key

A new fact worth keeping per repository becomes a `claude.<name>` key, lowercase with hyphens. Add it to the table above first, so that this repository tracks what the key means. Then add its `<WORLD>_<NAME>` variable to `WORLD_KEYS` in `skills/repo-world/scripts/repo_world.py` and to `worlds.example.env`. Add it to `REQUIRED_KEYS` only when work fails without it. Real values belong in the worlds file, never in this repository.
