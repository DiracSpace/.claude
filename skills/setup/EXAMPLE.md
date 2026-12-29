# Examples — setup

`/setup [check]`

| Invocation | Effect |
| --- | --- |
| `/setup` | Checks every area, then fixes each gap after a yes |
| `/setup check` | Reports the status table and changes nothing |

**Refuses:** to read or print the worlds file; to delete a second clone; to install tools; to write anything without a yes.

## A first run on a new machine

```
> /setup

needed  workspace-root  CLAUDE_WORKSPACE_ROOT is not set in settings.json
                        fix: setup_check.py set-root /home/me/Proyectos
needed  world-hooks     not registered: SessionStart, SubagentStart
...

Hooks and scripts look for your world folders under the workspace root, and without it they
fall back to ~/Documents. I'll run:

  uv run --script ~/.claude/skills/setup/scripts/setup_check.py set-root /home/me/Proyectos

OK to run it?
> yes
Set CLAUDE_WORKSPACE_ROOT = /home/me/Proyectos in ~/.claude/settings.json.

needed  vault-clone     no /home/me/Proyectos/Personal-Vault

The architecture notes live in the private Vault, and the worlds file goes inside it. Which SSH host should
the repository URL use?
> <ssh-host>
I'll run:

  git clone git@<ssh-host>:DiracSpace/Personal-Vault.git "/home/me/Proyectos/Personal-Vault"

OK to run it?
> yes
```

## The final report

| Check | Status |
| --- | --- |
| claude-home | ready |
| workspace-root | fixed |
| vault-clone | fixed |
| worlds-file | still needed: `Personal-Vault/Workspace/worlds.env` is not committed, so a clone never brings it. |
| world-hooks | fixed |
| install-gate | fixed |
| conventions | fixed |
| vault-plugins | still needed: `<name>@<marketplace>` is installed, with options to enter with `/plugin configure`. |
| clones | still needed: waits for the worlds file, then `scripts/clone-workspace.sh` |

Start a new session in a world repository: its first message shows the world bootstrap.
