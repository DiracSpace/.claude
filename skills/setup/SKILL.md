---
name: setup
description: Checks and finishes the one-time setup this Claude configuration needs on a machine — the ~/.claude clone, uv and gh, the workspace root, the private worlds file and Vault notes, the world bootstrap and install gate hooks, on-demand convention rules, claude-sync, each clone's world, and Tailscale with a secret store for remote environments. Use on a new machine, when a session starts with "Machine setup incomplete", or when the world context is missing at session start.
argument-hint: "[check]"
allowed-tools: Read Bash(uv run --script *setup_check.py check*) Bash(git -C * fetch*)
---

This skill gets a machine from a fresh clone to sessions that start knowing their world. For each gap it says why it matters and what it will run, asks, runs it, and checks again. Every step is detected first, so running the skill again is always safe. [`scripts/setup_check.py`](./scripts/setup_check.py) does the detecting and the settings writes. The other fixes are the commands the other skills already own.

End state: every check reads `ready`, or the user knows which ones are still needed and why.

The script is `uv run --script $HOME/.claude/skills/setup/scripts/setup_check.py` (below: `setup_check`).

## Parameters

- **`[check]`**: report only. Run Steps 1 and 3 and change nothing.

## Ground rules

1. **Ask before every write.** Show the exact command, run it only after a yes, and treat each yes as covering that one command.
2. **Never handle a secret.** The worlds file is checked for existence only. Never open it, print it, or ask for its values in the chat: the user fills it in. The same goes for a plugin's options: the user enters them with `/plugin configure`, and they never go on a command line, where `--config` would leave them in the history.
3. **Never delete.** A second clone of this repository is reported. Removing it is the user's job, once its work is pushed.
4. **One fix at a time, in table order.** Later checks depend on earlier ones: the Vault and the clones are unknown until the workspace root is set, the notes arrive with the Vault, and the worlds file is created inside it.

## Execution Steps

### Step 1 — Check

```bash
git -C ~/.claude fetch --quiet origin
git -C "<root>/Personal-Vault" fetch --quiet origin
setup_check check
```

Run the second fetch only when the workspace root is set and the Vault is there; `<root>` is `CLAUDE_WORKSPACE_ROOT`. The fetches make `claude-home` and `vault-clone` compare against the real remotes. When one fails, say the comparison may be stale. Show the result as a table: check, status, what it means. When the user passed `check`, go to Step 3.

### Step 2 — Fix each gap

Work through each `needed` and `warn` row in order. Say why in one sentence, show the command, ask, run it, and report the result. After the `workspace-root` or `vault-clone` fix, run `setup_check check` again: the rows below it change.

| Check | Why it matters | Fix |
| --- | --- | --- |
| `claude-home` | Sessions load only `~/.claude`. A clone that is behind, or a second clone, means a change you merged never reaches a session. | The command the check shows, `git -C "<clone>" pull --ff-only --no-rebase origin main`, offered only when the clone is on `main`, behind, not ahead, and git's dry run accepts the fast-forward. A diverged clone, one behind on another branch or a detached HEAD, one git would refuse to fast-forward (the check gives git's reason), and a second clone are reported only. |
| `tools` | Every script runs through uv, and `gh` runs as each repository's account. | Install hints only. Never install them yourself. |
| `workspace-root` | Hooks and scripts find the world folders, the worlds file and the Vault under it. Without it they look in `~/Documents`. | `setup_check set-root <folder>`, with the folder the check proposes |
| `vault-clone` | The repository list and the architecture notes live in the private Vault, and the worlds file goes inside it. | The command the check shows (for a clone, pick the SSH host first, as below): `git clone` when `<root>/Personal-Vault` is missing, `git -C "<root>/Personal-Vault" pull --ff-only` when it is behind. If git fails, report its error (on a new machine, usually the SSH key or host alias, see [`scripts/README.md`](../../scripts/README.md)) and try no other repository URL unless the developer picks another host. A folder that is not the Vault, or one with local commits, is reported only. The Vault is private and only the DiracSpace account can retrieve it: for anyone else the clone fails, which is expected. Say so, leave the row `needed` and carry on; never look for another way in. |
| `worlds-file` | `/repo-world` stamps each clone's identity and world from it. | It is not committed, so a clone never brings it. After `vault-clone`, the user restores their own copy, or copies `skills/repo-world/worlds.example.env` to the path shown and fills it in. If the check shows a name with an invisible character, say so: that file is not found under its expected name. |
| `vault-notes` | The Vault's `Architecture/` notes are the authority the world bootstrap points to. | They arrive with the Vault: close `vault-clone` first. Notes still missing from an up-to-date Vault are reported only. |
| `world-hooks` | SessionStart gives each session its world, its paths and its setup gaps. SubagentStart gives each subagent the same map. SessionStart and CwdChanged also export `GH_TOKEN` for the repository's `claude.github-account`, so scripts that call `gh` run as it. | `uv run --script ~/.claude/skills/repo-world/scripts/repo_world.py setup` |
| `install-gate` | Keeps unchecked package versions off the machine (`package-installs.md`). | `uv run --script ~/.claude/skills/safe-install/scripts/package_guard.py setup` |
| `public-guard` | This repository is public. The hook, on the Bash and PowerShell tools, reviews what a commit, push, issue or pull request text would publish, and blocks anything that shows how the worlds are built (`sensitive-architecture.md`). | `uv run --script ~/.claude/skills/public-guard/scripts/public_guard.py register` |
| `conventions` | The synced C#, Python and design conventions are thousands of lines. Loaded in every session, they bury the world rules. | `setup_check exclude-conventions`. The `conventions-*.md` rules tell Claude to read them when it touches matching code. A rule that still `@`-imports one is reported: an import loads at startup even in a rule scoped by `paths`. |
| `plugins` | A skill in a plugin (`work`, `dotnet`, `finance`) is invisible to the model until the plugin is enabled, so it never offers `incident-investigate` and the like. Only a warning. | `claude plugin marketplace add "<home>"` when the marketplace is unknown, then `claude plugin install <name>@<marketplace>` for each missing plugin. Each is a write: show it and ask. Say it in one line: "<names> not enabled: the model cannot see their skills or MCP servers." |
| `vault-plugins` | The Vault can ship its own marketplace, in `Personal-Vault/Workspace/claude-plugins`, for plugins that must not be public, such as MCP server definitions. Only a warning. | As for `plugins`, with the commands the check shows. Then, for each one installed, `claude plugin configure <name>@<marketplace>`, which shows its options and which are unset, and no values. For an unset option, the user runs `/plugin configure <name>@<marketplace>`. A server that signs in through the browser is finished in `/mcp`. |
| `claude-sync` | Rules and skills from other repositories come from claude-sync. The other checks pass without them, though the `conventions-*.md` rules have nothing to read until they are there. The command comes from installing the binary generated by https://github.com/DiracSpace/ClaudeSync, and the lock file appears after the first `claude-sync update`. Optional: a missing command or lock file is only a warning. | The user installs the binary and runs `claude-sync update`. Install hints only. |
| `clones` | A clone without `claude.world` starts its sessions with an unknown world, and may have no commit identity. This includes the Vault. | `scripts/clone-workspace.sh` backfills every listed clone. Alternatively, `/repo-world` in each one. |
| `remote-env` | The `remote-env` skill reaches each world's remote environments over Tailscale, and keeps database passwords in the OS secret store. Optional: only a warning. | The user installs Tailscale and signs in (`tailscale up`); on Linux, the package that provides `secret-tool`. Install hints only. |

**Picking the SSH host.** The clone command holds `<ssh-host>`. Read only the `Host` and `HostName` lines of the SSH config (`~/.ssh/config`), keep the hosts whose `HostName` is `github.com`, and ask the developer which one to use, offering `github.com` itself too. Never guess, never mention the other hosts, and never write the chosen alias into a file, commit or comment of this repository. Then show the command with the host filled in, and ask before running it.

A fix that needs the user, such as the worlds file or a tool install, stays `needed`. Say what they need to do and move on.

### Step 3 — Report

Run `setup_check check` again and end with a status table, one row per check, marked **ready**, **fixed** (this run), or **still needed**, with the reason. An enabled plugin can still lack its options, so run `claude plugin configure <name>@<marketplace>` for each Vault plugin, and report one with unset options as **still needed**. Hooks and settings take effect in the next session, so when any of them changed, say: start a new session in a world repository, and its first message shows the world bootstrap.
