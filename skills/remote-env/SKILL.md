---
name: remote-env
description: Lists, checks, inspects and queries a world's remote environments (the Constelutions VPS, EdWire Development, QA and Production USC) over Tailscale SSH, with database passwords kept in the OS secret store and each environment's tier (local, nonprod, production) enforced. Use when a task needs live data from a remote database, to see which environments a world has, or to set up a target's password. Host checks and patch scripts for CVEs go through the `security` plugin, which calls this runner's `inspect`, `push` and `run-script`.
argument-hint: "[list | check | <world>/<env>/<target> <question>]"
allowed-tools: Bash(uv run --script *remote_env.py list*) Bash(uv run --script *remote_env.py check*) Bash(uv run --script *remote_env.py secret status *)
---

The runner reaches each remote environment through a Tailscale SSH tunnel and asks the database through a driver, so no SSH key, SSH agent or local database client is involved. [`scripts/remote_env.py`](./scripts/remote_env.py) does the work. This file says what to run and when to ask. The policy for each world is in the rule `remote-environments.md`.

The script is `uv run --script $HOME/.claude/skills/remote-env/scripts/remote_env.py` (below: `remote_env`).

| Piece | Where it lives |
| --- | --- |
| Environments, nodes, targets (no secrets) | `<root>/Personal-Vault/<World>/environments.json`, private |
| Passwords | Windows DPAPI or the Linux Secret Service, set only by the user |
| Policy per tier | `rules/remote-environments.md` |
| Host block (distro, protected services and ports) | the same descriptor, `host`; `list` shows it |

End state: the question is answered from the environment the user meant, within its tier, and no secret has been read, printed or saved.

## Parameters

- **`list`**: every environment of every world, with its tier, node, whether it is online and whether each target's password is set.
- **`check`**: Tailscale, the secret store and the descriptors, with the fix for each gap.
- **`<world>/<env>/<target> <question>`**: answer the question from that target. Leave out the reference and the skill infers it from the session's world and the question, and confirms it.

## Ground rules

1. **Only through the runner.** Never `ssh` to a VPS hostname, `tailscale ssh` by hand, `scp`, or a database client with a password. The runner is how the tier is enforced. For a host (not a database) it offers `inspect --probe <name> [--arg v]`, a fixed read-only probe or `local` for this machine, and, for the `security` plugin's reviewed patch scripts only, `push` and `run-script`. Those are used by the `cve-audit`, `patch-apply` skills, not for ad hoc commands.
2. **Production asks once per session.** Before the first query on a `production` environment, ask the user, naming it as production. A yes covers read-only queries on it for the rest of the session, while that yes can still be seen in the conversation. Pass `--approved` only then. A summarized conversation asks again.
3. **Production is read-only.** Never pass `--write` to production; the runner refuses, and the database session is read-only anyway.
4. **Nonprod writes ask every time.** Show the exact SQL and wait for a yes before passing `--write`. The yes covers that one statement. The runner refuses DDL and destructive statements (`DELETE`, `TRUNCATE`, `DROP` and the like) whatever the yes.
5. **Never touch a secret.** Never ask for a password, read it, print it or pass it on a command line. Only the user runs `secret set`.
6. **Never save a production result to a file.** Print it, summarize it, and stop there. The `security` plugin's specs under `<root>/patches/` are the one exception: minimal facts only.
7. **A refusal is final.** Exit code 4 prints the reason; report it and ask. Never look for another way into the same system.

## Execution Steps

### Step 1 — Pick the environment

Run `remote_env list` and take the environments of the session's world (the World bootstrap names it). Match the user's words to an environment and a target. When more than one fits, or none, ask with AskUserQuestion, one option per candidate with its tier. Say the tier in the question when it is `production`.

### Step 2 — Check the path

When `list` shows the node offline, a password not set or a problem, run `remote_env check` and report its `needed` rows with their fix. A missing password is fixed by the user:

```
! uv run --script ~/.claude/skills/remote-env/scripts/remote_env.py secret set <world>/<env>/<target>
```

A target that does not exist yet is added with the `onboard-service` skill, never by hand.

Stop there until the user says it is done.

### Step 3 — Approve

- `production`: ask once per session (Ground rule 2).
- `nonprod` or `local` with a write: show the SQL and ask (Ground rule 4).
- A read on `nonprod` or `local`: no question. Name the environment in the reply.

### Step 4 — Query

```bash
remote_env query <world>/<env>/<target> --sql "<SQL>" [--approved] [--write]
```

Write SQL that answers the question with few rows: aggregate, filter and `LIMIT`. The runner returns at most 500 rows and says `"truncated": true` beyond that. Each call opens and closes its own tunnel, so batch related reads into one statement when you can.

### Step 5 — Report

Answer the question from the rows, naming the environment and its tier. Separate what the data shows from what you infer. Never paste a production result into a file.
