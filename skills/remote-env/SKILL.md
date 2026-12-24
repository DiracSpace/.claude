---
name: remote-env
description: Queries live logs and databases in a world's remote environments (EdWire Development, QA and Production USC; the Constelutions VPS), read-only by tier, with every secret kept in the OS secret store. Use when debugging a deployed service needs its Elasticsearch logs or live data, when the user mentions Kibana or logs without giving a file, to see which environments a world has, or to set a target's password or API key.
argument-hint: "[list | check | <world>/<env>/<target> <question>]"
allowed-tools: Bash(uv run --script *remote_env.py list*) Bash(uv run --script *remote_env.py check*) Bash(uv run --script *remote_env.py secret status *)
---

The runner is the one way to read a remote environment. A database is reached through a Tailscale SSH tunnel and a driver, so no SSH key, SSH agent or local database client is involved. Logs are reached over HTTPS with a read-only API key. [`scripts/remote_env.py`](./scripts/remote_env.py) does the work. This file says what to run and when to ask. The policy for each world is in the rule `remote-environments.md`.

The script is `uv run --script $HOME/.claude/skills/remote-env/scripts/remote_env.py` (below: `remote_env`).

| Piece | Where it lives |
| --- | --- |
| Environments, nodes, targets (no secrets) | `<root>/Personal-Vault/<World>/environments.json`, private |
| Passwords and API keys | Windows DPAPI or the Linux Secret Service, set only by the user |
| How to query each kind | Postgres: Step 4. Elasticsearch: [`ELASTICSEARCH.md`](./ELASTICSEARCH.md), read only for a target of that kind |
| Policy per tier | `rules/remote-environments.md` |

End state: the question is answered from the environment the user meant, within its tier, and no secret has been read, printed or saved.

## Parameters

- **`list`**: every environment of every world, with its tier, node, whether it is online and whether each target's password is set.
- **`check`**: Tailscale, the secret store and the descriptors, with the fix for each gap, and the log exports still on disk.
- **`exports list|delete`**: the log exports still on disk under `<root>/dumps/remote-env/`.
- **`sdlc-connections`**: write the sdlc connections that point to the targets (see "The sdlc plugin").
- **`<world>/<env>/<target> <question>`**: answer the question from that target. Leave out the reference and the skill infers it from the session's world and the question, and confirms it.

## Ground rules

1. **Only through the runner.** Never `ssh` to a VPS hostname, `tailscale ssh` by hand, or a database client with a password. The runner is how the tier is enforced.
2. **Production asks once per session.** Before the first query on a `production` environment, ask the user, naming it as production. A yes covers read-only queries on it for the rest of the session, while that yes can still be seen in the conversation. Pass `--approved` only then. A summarized conversation asks again.
3. **Production is read-only.** Never pass `--write` to production; the runner refuses, and the database session is read-only anyway.
4. **Nonprod writes ask every time.** Show the exact SQL and wait for a yes before passing `--write`. The yes covers that one statement. The runner refuses DDL and destructive statements (`DELETE`, `TRUNCATE`, `DROP` and the like) whatever the yes.
5. **Never touch a secret.** Never ask for a password, read it, print it or pass it on a command line. Only the user runs `secret set`.
6. **Never save a production database result to a file.** Print it, summarize it, and stop there. Logs are the exception: `logs --export` may save production logs, under the same approval as reading them.
7. **Clean up exports.** A log export is deleted with `exports delete` once the issue is resolved, a production one first of all. Say it was deleted.
8. **A refusal is final.** Exit code 4 prints the reason; report it and ask. Never look for another way into the same system.

## Execution Steps

### Step 1 — Pick the environment

Run `remote_env list` and take the environments of the session's world (the World bootstrap names it). Match the user's words to an environment and a target. When more than one fits, or none, ask with AskUserQuestion, one option per candidate with its tier. Say the tier in the question when it is `production`.

### Step 2 — Check the path

When `list` shows the node offline, a password not set or a problem, run `remote_env check` and report its `needed` rows with their fix. A missing password or key is stored by the user, in their own terminal and not in the chat:

```
uv run --script "$HOME/.claude/skills/remote-env/scripts/remote_env.py" secret set <world>/<env>/<target>
```

A target that does not exist yet is added with the `onboard-service` skill, never by hand. When the user asks how to set up log access, guide them through its [`SETUP.md`](../onboard-service/SETUP.md).

Stop there until the user says it is done.

### Step 3 — Approve

- `production`: ask once per session (Ground rule 2).
- `nonprod` or `local` with a write: show the SQL and ask (Ground rule 4).
- A read on `nonprod` or `local`: no question. Name the environment in the reply.

### Step 4 — Query

For a target of kind `elasticsearch`, follow `ELASTICSEARCH.md` and use `remote_env logs`. For `postgres`:

```bash
remote_env query <world>/<env>/<target> --sql "<SQL>" [--approved] [--write]
```

Write SQL that answers the question with few rows: aggregate, filter and `LIMIT`. The runner prints at most 500 rows and 24,000 characters of them, and says `"truncated": true` beyond either; a `hint` says how to narrow the query. Run one query per command, so the host never saves a long output to a file. Each call opens and closes its own tunnel, so batch related reads into one statement when you can.

### Step 5 — Report

Answer the question from the rows, naming the environment and its tier. Separate what the data shows from what you infer. Never paste a production result into a file; a log export is the one exception.

## The sdlc plugin

An sdlc **connection** and a remote-env **target** are the same thing under two names: one system, in one environment, as one identity. `edwire/qa/logs` here is the connection `edwire-qa-logs` there.

- **Generate, never hand-write.** `remote_env sdlc-connections` plans one connection per target and `--apply` writes them, after a yes. Run it again after onboarding a target. It never touches a connection the user made.
- **No `.env`.** A generated connection holds only the target's reference, and its instructions call this runner. That keeps the secret in the OS store and the tier enforced, whichever skill started the query.
- **A system no kind here covers** keeps its own sdlc connection and `.env`, by that plugin's rules, until remote-env gains the kind. The plugin itself is synced from elsewhere: never change it.

## Adding a kind

A kind is one module beside [`kind_postgres.py`](./scripts/kind_postgres.py) and [`kind_elasticsearch.py`](./scripts/kind_elasticsearch.py), holding its checks and its read. It then needs its target fields in `parse_targets`, its verb, an onboarding verb in `onboard-service`, and a reference file here when its use does not fit in Step 4.
