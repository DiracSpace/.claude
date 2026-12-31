---
name: repo-world
description: Shows or sets the current repository's world (edwire, constelutions, personal, vault), git identity, gh account and ticket context, kept in the repository's own local git config, and prints the world bootstrap (where the world's docs and Vault notes are). Use when a commit fails with "Author identity unknown", when a session warns that a repository is not set up or has no claude.world, to print the world bootstrap again, or once per machine to register the SessionStart, SubagentStart and CwdChanged hooks.
argument-hint: "[world | brief | setup]"
allowed-tools: Read Bash(uv run --script *repo_world.py show *) Bash(uv run --script *repo_world.py brief *) Bash(uv run --script *repo_world.py detect *) Bash(uv run --script *repo_world.py ticket-context *) Bash(uv run --script *repo_world.py stamp * --dry-run)
---

Each clone keeps its own facts in `.git/config`, written with `git config --local`, so they are never committed. The values come from the private worlds file, so no email ever reaches a public repository. [`scripts/repo_world.py`](./scripts/repo_world.py) does the work; this file says what to run and when to ask. What each key is for is in the rule `repo-config.md`.

| Key | Holds |
| --- | --- |
| `user.name`, `user.email` | The world's commit identity |
| `claude.world` | `edwire`, `constelutions`, `personal` or `vault` |
| `claude.github-account` | The account `gh` runs as in this repository |
| `claude.ticket-context` | `<namespace>[/<product>]` for the ticket skills |

End state: the repository holds every key the worlds file has for its world, or the user knows which ones are missing or conflict.

The script is `uv run --script $HOME/.claude/skills/repo-world/scripts/repo_world.py` (below: `repo_world`).

## Parameters

- **`[world]`**: `edwire`, `constelutions`, `personal` or `vault`. Leave it out to show the keys and detect the world.
- **`brief`**: print the world bootstrap for the current repository: the world, its docs, its Vault notes and the order to read them in.
- **`setup`**: register the SessionStart, SubagentStart and CwdChanged hooks on this machine.

## Ground rules

1. **Writes ask first.** Every `git config` write is shown as the exact command and runs only after a yes.
2. **Never invent an identity.** A name, email or account comes from the worlds file or from the user, never from a guess.
3. **Never overwrite.** `stamp` sets only missing keys. A conflict is reported; changing it is the user's call.
4. **Never `--global`.** One global identity is wrong for at least one world.
5. **No values in this repository.** Real names, emails and accounts belong in the worlds file in Personal-Vault.

## Execution Steps

### Step 0 — One-time setup (`setup`)

Only when the user passed `setup`; then stop. Ask first, because it changes `~/.claude/settings.json`:

```bash
repo_world setup
```

It registers three hooks, replacing earlier entries of this script and keeping everything else in the file:

- **`repo_world session-context`** (SessionStart). It gives the session the repository's keys and the **World bootstrap**: the absolute paths of the world's public docs, its Vault notes (one line per note) and the repository's `CONTEXT.md` and ADRs, with the order to read them in. When the repository or the machine is not fully set up, it also shows the user a warning at startup and tells Claude to offer the fix in its first reply. It also adds one line that points to `ticket-context`, naming the world's other name when the worlds file gives one.
- **`repo_world ticket-context [dir] [--world W]`** (run before the first ticket skill, not a hook). The ticket skills may know a world by another name, and their folders can differ between machines. It checks which of the two names they have here, and the product under it, and either names the one to use or gives the question to ask, with the command that saves the answer in the clone. It writes nothing.
- **`repo_world subagent-context`** (SubagentStart). It gives every subagent the world and the same paths in about ten lines.
- **`repo_world cwd-environment`** (CwdChanged). It points `GH_TOKEN` at the new folder's `claude.github-account`, or clears it when the folder has none. SessionStart does the same for the starting folder, and tells Claude to ask the user for `! gh auth login ...` when `gh` holds no login for the account. On Linux and macOS the env file holds a lookup (`gh auth token --user <account>`), never the token; on Windows PowerShell accepts only plain values, so it holds the token.

`/setup` runs this along with the rest of the machine setup.

### Step 0b — Brief (`brief`)

Only when the user passed `brief`; then stop.

```bash
repo_world brief
```

Show its output as it is, then read the files it names, as it says.

### Step 1 — Show

```bash
repo_world show
```

When `claude.world` is set and the user passed no world, report the keys and stop.

### Step 2 — Pick the world

Use the world the user passed. Otherwise run `repo_world detect` and propose its answer, naming how it was found (folder or remote owner). When it prints nothing, ask with AskUserQuestion, one option per world.

### Step 3 — Preview

```bash
repo_world stamp . --world {world} --dry-run
```

Report each `would run:` command, each `conflict` and each `missing` line. A `missing` line is a required key (`user.name`, `user.email`): without it commits fail. A `not set (optional)` line is a key the world simply has no value for; mention it once and move on. A first line `no worlds file at ...` means the file does not exist yet: say so before anything else. A `missing` value means the worlds file (`<root>/Personal-Vault/Workspace/worlds.env` by default, where `<root>` is `$CLAUDE_WORKSPACE_ROOT`, else `~/Documents`; another path with `--worlds-file`) lacks it: ask the user for the value, or to add it to the file. `worlds.example.env` beside this file shows the variable names.

### Step 4 — Write

After the user says yes, run the same command without `--dry-run`. For a value the user typed in, run `git config --local {key} "{value}"` after the same yes. Then run Step 1 again and report the result.
