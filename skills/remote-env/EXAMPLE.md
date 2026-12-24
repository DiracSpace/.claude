# Examples — remote-env

`/remote-env [list | check | <world>/<env>/<target> <question>]`

| Invocation | Effect |
| --- | --- |
| `/remote-env list` | Shows each environment's tier, node, online state and whether its passwords are set |
| `/remote-env check` | Reports Tailscale, the secret store and the descriptors, with the fix for each gap |
| `/remote-env constelutions/production/fincaapp how many projects were created this week?` | Asks once to approve production, then runs a read-only query through the tunnel |
| `/remote-env edwire/qa/logs which services logged errors in the last two hours?` | Counts the errors by service, then reads the few rows that matter |

**Refuses:** a production query without the session's approval; any write to production; a destructive or schema statement on nonprod; `secret set` from anywhere but the user's own terminal.

## A first production read

```
> how many FincaApp projects were created this week?

The Constelutions world has one remote environment, production (production tier).
May I run read-only queries on constelutions/production for the rest of this session?

> yes

remote_env query constelutions/production/fincaapp --approved \
  --sql "select count(*) from projects where created_at >= date_trunc('week', now())"

{ "target": "constelutions/production/fincaapp", "tier": "production", "read_only": true,
  "columns": ["count"], "rows": [{"count": 4}], "row_count": 1, "truncated": false }

Four projects were created this week (constelutions/production, read-only).
```

## Logs behind an error

```
> the invite fails in QA, no idea why

remote_env logs edwire/qa/logs --since 2h \
  --esql 'FROM <streams> | WHERE log.level == "Error" | STATS c = COUNT(*) BY service.name, error.type | SORT c DESC'

{ "tier": "nonprod", "rows": [{"c": 12, "service.name": "Acme.Invites", "error.type": "TimeoutException"}], ... }

remote_env logs edwire/qa/logs --since 2h \
  --esql 'FROM <streams> | WHERE error.type == "TimeoutException" | KEEP @timestamp, message, trace.id | SORT @timestamp DESC | LIMIT 5'

All 12 errors in the last two hours are timeouts in the invites service (edwire/qa, read-only).
```

## A password not set yet

```
> /remote-env list

constelutions/production  production  node online  fincaapp: password not set

Run this in your own terminal, so the password goes straight to the OS secret store:
uv run --script "$HOME/.claude/skills/remote-env/scripts/remote_env.py" secret set constelutions/production/fincaapp
```

## A refused write

```
remote_env query edwire/qa/app --write --sql "delete from sessions where expired"

{"refused": true, "reason": "edwire/qa allows only non-destructive writes; refused because of DELETE"}

QA allows inserts and updates only. Deleting rows there is off limits.
```
