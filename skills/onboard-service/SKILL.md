---
name: onboard-service
description: Onboards a service in a world's remote environment so the remote-env skill can query it read-only. For Postgres, it finds the instance on the node over Tailscale SSH, creates or updates a read-only user through docker exec, stores a generated password in the OS secret store, and adds the target to the private descriptor. For Elasticsearch logs, it prints the Kibana steps for a personal read-only API key and adds the target. Use when the user asks how to set up or connect a database or log source, or wants to add a target or renew a password or an expired API key.
argument-hint: "<world>/<env> [postgres <container> <target> | elasticsearch <target>]"
allowed-tools: Bash(uv run --script *onboard.py discover *) Bash(uv run --script *onboard.py postgres *) Bash(uv run --script *onboard.py elasticsearch *)
---

Onboarding is the one write the remote-env workflow makes on a server. It creates a database user, so it runs as a plan first and changes nothing until the user approves that exact plan. [`scripts/onboard.py`](./scripts/onboard.py) drives it. Each kind of service has its own module beside it; [`scripts/postgres.py`](./scripts/postgres.py) and [`scripts/elastic_logs.py`](./scripts/elastic_logs.py). The steps below are for Postgres; Elasticsearch has its own section.

The script is `uv run --script $HOME/.claude/skills/onboard-service/scripts/onboard.py` (below: `onboard`). It reuses the remote-env skill's descriptor, node lookup, SSH command and secret store.

| Kind | Admin access | What it creates |
| --- | --- | --- |
| `postgres` | `docker exec -i <container> psql` as the image's admin user, on the node | One login role per instance with `pg_read_all_data` (every table in every database, now and later; Postgres 14+), `default_transaction_read_only = on`, a 30 s statement timeout and a 5-connection limit |
| `elasticsearch` | None: the user creates the key in Kibana, signed in as themselves | A personal API key that reads the listed log streams only. It expires in 90 days; outside production an expiry is optional |

End state: the target is in `Personal-Vault/<World>/environments.json`, its password is in this machine's secret store, and a read-only query through remote-env answers. Nobody has seen the password.

## Parameters

- **`<world>/<env>`**: the environment, as `remote_env.py list` names it.
- **`postgres <container> <target>`**: the container on the node and the target name to add, one target per instance. Leave them out and the skill discovers the candidates and asks.
- **`--database`**: the target's default database, `postgres` by default. A query reaches any other database on the instance with `remote_env.py query --database`.
- **`--role`**: the user to create, `claude_ro` by default, one per instance. Re-running the onboarding rotates its password.

## Ground rules

1. **Plan, then one yes.** Run without `--apply` first and show the user the plan as it prints. Run `--apply` only after the user says yes to that plan, in this session, naming the environment. A changed container, database, role or target is a new plan and a new question.
2. **Production needs the user's own request.** Onboarding writes to production. Start only when the user's message asks for it, never because a task would be easier with a new target.
3. **Never see the password.** The script generates it, sends Postgres only its SCRAM verifier, and stores it. Never print it, ask for it, or read it back.
4. **Read-only discovery is not a write.** `discover` and the plan read container metadata only; the container's environment, which holds its admin password, is never read.
5. **An exposed port is the user's to fix.** When the plan warns that the port is published on every interface, say so plainly: the instance is reachable from the internet. Fixing it is a Coolify change, not part of onboarding.
6. **A refusal or failure is final.** Report it and ask. Never fall back to another admin path.

## Execution Steps

### Step 1 — Discover

```bash
onboard discover <world>/<env>
```

It lists the Postgres containers on the node with the endpoint the tunnel would use. When Tailscale SSH asks for a browser sign-in, give the user the link from the error and wait. When the SSH user can run neither `docker` nor `sudo -n docker`, stop: that access is the user's to grant.

Ask with AskUserQuestion which container and what target name, unless the user already said. Propose a target name after the instance's Coolify resource (`infra-postgres`, `client-postgres`), which `docker inspect` shows as the container's network.

### Step 2 — Plan

```bash
onboard postgres <world>/<env>/<target> --container <container>
```

Show the user the whole plan: the container, the admin user, the role, what it reads, the tunnel endpoint with its note, the descriptor entry, and the SQL with the verifier redacted. Say that the role reads every database on the instance, including any credentials stored there. Ask for a yes, naming the environment and its tier.

### Step 3 — Apply

After the yes, run the same command with `--apply`. It runs the SQL in one transaction, then stores the password, then writes the target to the descriptor. When the SQL fails, nothing is stored or written. When storing fails after the SQL succeeded, running the same command again rotates the password, so say that.

### Step 4 — Verify

Through the remote-env skill, with the approval the user gave for this environment:

```bash
uv run --script ~/.claude/skills/remote-env/scripts/remote_env.py query <world>/<env>/<target> --approved \
  --sql "select current_user, current_setting('default_transaction_read_only') as read_only"
```

Report the user and `read_only = on`. On another machine, the user stores the password there by running this step again with `--apply` (it rotates the password for every machine), or by setting it with `remote_env.py secret set` if they keep it elsewhere.

## Elasticsearch logs

[`SETUP.md`](./SETUP.md) is the same setup written for the user, from finding the address to the first query. When they ask how to set it up or get stuck, read it and guide them one step at a time.

Nothing here contacts the cluster, so there is no server write to approve; only the descriptor changes.

1. **Gather.** The log streams come from the world's Vault note, `Personal-Vault/<World>/Architecture/logs.md`. Take the deployment's real name from the Vault notes when they list it. Otherwise ask the user for its address, and never for the key. A Kibana address (`.kb.`) becomes the Elasticsearch one by changing that part to `.es.`.
2. **Plan.** `onboard elasticsearch <world>/<env>/<target> --url <url> --stream <pattern> [--stream ...] [--tier <tier>]`. The tier is required for a new environment. Show the plan and ask for a yes.
3. **Apply.** Run it again with `--apply`, and give the user the Kibana steps it prints. They create the key and store it with `secret set`, in their own terminal.
4. **Verify.** `remote_env check`, then one count through `remote_env logs`, with the approval the tier needs. Then offer `remote_env sdlc-connections`.

**Renewing a key** needs no onboarding: the user creates another key in Kibana with the same restriction (step 2 prints it again), and `secret set` replaces the key and records its new expiry. Then verify.

## Adding a kind

A new kind (MongoDB, SQL Server) gets its own module beside `postgres.py`, holding the provisioning commands, the endpoint choice and the target entry, and its own verb in `onboard.py`. The remote-env runner needs a driver for the kind before its targets can be queried.
