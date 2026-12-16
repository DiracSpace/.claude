# Workspace clone scripts

Set up a machine's repositories in one command. The scripts clone [Personal-Vault](https://github.com/DiracSpace/Personal-Vault) first, then read a repository list and clone every listed repository into one folder per world. The list is `Personal-Vault/Workspace/repos.txt` unless you pass another file with `-ListFile` (PowerShell) or `--list-file` (bash).

| File | What |
| --- | --- |
| `clone-workspace.ps1` | The script for PowerShell 7 |
| `clone-workspace.sh` | The same script for bash 4.3 or newer (Git Bash works) |
| `repos.example.txt` | The format of the repository list |
| `worktreeinclude/` | One `.worktreeinclude` template per world |

Both scripts behave the same. Use whichever shell you have.

```mermaid
flowchart TD
    A[Clone Personal-Vault<br/>to root/Personal-Vault] --> B{List file given?}
    B -->|no| B1[Read Personal-Vault/Workspace/repos.txt]
    B -->|yes| B2[Read the file from -ListFile / --list-file]
    B1 & B2 --> C
    C{Section} -->|work| D[root/edwire/repo]
    C -->|startup| E[root/constelutions/repo]
    C -->|personal| F[root/personal/repo]
    D & E & F --> G[Install .worktreeinclude<br/>in each new clone]
    G --> H[Stamp world and git identity<br/>in each folder's local git config]
```

## Before you run it

1. **Git and an SSH key per account.** Each URL's SSH host alias picks the GitHub account, so `~/.ssh/config` needs both aliases:

   | Alias | Account | Used for |
   | --- | --- | --- |
   | `github-edwire` | the work account | `[work]` |
   | `github-diracspace` | the personal account | `[startup]`, `[personal]` and Personal-Vault |

   The keys come from the Bitwarden SSH agent. On Windows, git must use Windows OpenSSH, because Git for Windows' bundled `ssh` cannot reach the agent. Both scripts warn when it doesn't. The fix:

   ```powershell
   git config --global core.sshCommand "C:/Windows/System32/OpenSSH/ssh.exe"
   ```

2. **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, to give each clone its world and git identity. Without uv the scripts still clone, and warn that the identity step was skipped.
3. **A repository list.** By default it is `Personal-Vault/Workspace/repos.txt`, which is private and arrives with Personal-Vault, so on a new machine the first run clones Personal-Vault, then reads it. With `-ListFile` / `--list-file` you supply your own file instead, and the default list is never read. Personal-Vault is still cloned first.
4. **The worlds file**, `Personal-Vault/Workspace/worlds.env`, holds the git name and email for each world. Without it the clones get no identity, and the scripts warn. See `skills/repo-world/worlds.example.env` for the variables.

## The repository list

By default the scripts read `<root>/Personal-Vault/Workspace/repos.txt`. To use a different list, such as a short one for a new machine or a test, pass `-ListFile` (PowerShell) or `--list-file` (bash) with its path. The format is the same.

One repository per line under a `[section]`. `#` starts a comment. An optional second column names the folder, when it should differ from the repository name.

```text
[work]
git@github-edwire:ExampleOrg/example-service.git

[startup]
git@github-diracspace:ExampleStartup/example-site.git

[personal]
git@github-diracspace:ExampleUser/.claude.git  dotclaude   # avoid a ".claude" folder: it would load as parent config
git@github-diracspace:ExampleUser/example-app.git
```

| Section | Folder under the root |
| --- | --- |
| `[work]` | `edwire/` |
| `[startup]` | `constelutions/` |
| `[personal]` | `personal/` |

A repository listed before any section, or under an unknown section, stops the script with the file and line number.

## Usage

The root defaults to `$CLAUDE_WORKSPACE_ROOT`, which `/setup` writes into `~/.claude/settings.json`, and then to `~/Documents`. So a repository lands at `<root>/edwire/<repo>`.

### PowerShell 7

```powershell
./scripts/clone-workspace.ps1 -WhatIf                         # preview, changes nothing
./scripts/clone-workspace.ps1                                 # clone everything missing
./scripts/clone-workspace.ps1 -Root D:\Workspace              # another root folder
./scripts/clone-workspace.ps1 -ListFile .\my-repos.txt        # another list
./scripts/clone-workspace.ps1 -ThrottleLimit 1                # one clone at a time (1-16, default 4)
```

### bash

```bash
./scripts/clone-workspace.sh --dry-run                        # preview, changes nothing
./scripts/clone-workspace.sh                                  # clone everything missing
./scripts/clone-workspace.sh --root /d/Workspace              # another root folder
./scripts/clone-workspace.sh --list-file ./my-repos.txt       # another list
./scripts/clone-workspace.sh --jobs 1                         # one clone at a time (1-99, default 4)
```

| PowerShell | bash | Default | Meaning |
| --- | --- | --- | --- |
| `-Root` | `--root` | `$CLAUDE_WORKSPACE_ROOT`, else `~/Documents` | Folder that holds one folder per world |
| `-ListFile` | `--list-file` | `<root>/Personal-Vault/Workspace/repos.txt` | The repository list |
| `-ThrottleLimit` | `--jobs` | 4 | Clones that run at once |
| `-WhatIf` | `--dry-run` | off | Show what would run and change nothing |

On a first run with `-WhatIf` or `--dry-run`, Personal-Vault isn't cloned, so the list doesn't exist yet. The script says so. Pass the list file explicitly to preview the rest.

### First run on a new machine

```powershell
git clone git@github-diracspace:DiracSpace/.claude.git ~/.claude
~/.claude/scripts/clone-workspace.ps1 -WhatIf
~/.claude/scripts/clone-workspace.ps1
```

When it ends, a table shows each folder as `cloned`, `skipped` or `failed`, with notes. Any failure makes the script exit with 1.

## What happens to each folder

- **Existing folders are skipped, never overwritten.** Run the script again at any time to pick up repositories added to the list.
- **A fresh clone gets a `.worktreeinclude`.** When the repository doesn't ship its own, the script copies the matching template from `worktreeinclude/` and hides it through `.git/info/exclude`, so it is never committed. It tells Claude Code which ignored local files to copy into each new worktree.

  | Template | World | Lists |
  | --- | --- | --- |
  | `work.worktreeinclude` | `[work]` | Claude local settings, `.env` files, .NET local settings, `.npmrc` |
  | `startup.worktreeinclude` | `[startup]` | Claude local settings, `.env` files, `appsettings.Local.json`, `Local.Build.props`, `env.g.dart` |
  | `personal.worktreeinclude` | `[personal]` | Claude local settings, `.env` files, `appsettings.Local.json` |

- **Every listed folder, new or existing, gets its world and identity** in its local git config: `claude.world`, `user.name`, `user.email`, and when set, `claude.github-account` and `claude.ticket-context`. Only missing keys are set, so a re-run backfills clones that were already there. A key that holds another value is reported as a warning, never changed. See the "Repository world" section of the root README.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `Permission denied (publickey)` | The SSH agent isn't reachable or the alias is missing. On Windows, set `core.sshCommand` as shown above. |
| `List file not found` | Personal-Vault isn't cloned yet, or has no `Workspace/repos.txt`. Pass `-ListFile` / `--list-file`. |
| `unknown section [x]` | Use only `[work]`, `[startup]` and `[personal]`. |
| `uv is not installed` | The clones still happen. Install uv and run the script again to set the identities. |
| `No worlds file at ...` | Create `Personal-Vault/Workspace/worlds.env` from `skills/repo-world/worlds.example.env`. |
| `bash 4.3 or newer is required` | macOS ships bash 3.2. Install a newer bash, or use the PowerShell script. |
