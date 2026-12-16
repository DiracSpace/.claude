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
```

## The final report

| Check | Status |
| --- | --- |
| claude-home | ready |
| workspace-root | fixed |
| worlds-file | still needed: create `Personal-Vault/Workspace/worlds.env`. The folder holds `worlds.example.env` with an invisible character at the end of its name. |
| world-hooks | fixed |
| install-gate | fixed |
| conventions | fixed |
| clones | still needed: waits for the worlds file, then `scripts/clone-workspace.sh` |

Start a new session in a world repository: its first message shows the world bootstrap.
