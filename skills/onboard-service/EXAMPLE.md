# Examples — onboard-service

`/onboard-service <world>/<env> [postgres <container> <target>]`

| Invocation | Effect |
| --- | --- |
| `/onboard-service constelutions/production` | Discovers the Postgres containers on the VPS and asks which one to onboard |
| `/onboard-service constelutions/production postgres pg-client client-postgres` | Prints the plan, asks for a yes, applies it, then verifies with a read-only query |
| `/onboard-service edwire/qa elasticsearch logs` | Prints the Kibana steps for a read-only key, and adds the log target after a yes |
| "How do I set up the logs of a new environment?" | Guides the user through [`SETUP.md`](./SETUP.md), one step at a time |

**Refuses:** to apply without a plan the user approved; to onboard production when the user's message didn't ask for it; to read a container's environment; to show the generated password.

## Onboarding a database

```
> onboard the client Postgres server on production

onboard discover constelutions/production

[ { "container": "pg-client", "image": "postgres:17-alpine",
    "endpoint": "127.0.0.1:5434", "note": "published on the node's loopback", "exposed": false } ]

onboard postgres constelutions/production/client-postgres --container pg-client

Onboard constelutions/production/client-postgres: a read-only Postgres user for the whole instance
- container: pg-client (admin user postgres, through docker exec on the node)
- reads: every table in every database on the instance, now and later (pg_read_all_data); never writes
- default database for queries: postgres (another one with `remote_env.py query --database`)
- role: claude_ro, password generated here, stored in this machine's secret store, never shown
- tunnel endpoint on the node: 127.0.0.1:5434 (published on the node's loopback)
- descriptor target: {"kind": "postgres", "host": "127.0.0.1", "port": 5434, "database": "postgres", "user": "claude_ro"}

SQL, run in one transaction:
ALTER ROLE "claude_ro" WITH LOGIN ... PASSWORD '<SCRAM verifier, redacted>';
GRANT pg_read_all_data TO "claude_ro";

Apply this plan on constelutions/production (production)?

> yes

constelutions/production/client-postgres: role claude_ro provisioned, password stored, target added to .../environments.json

remote_env query constelutions/production/client-postgres --database finca_app --approved --sql "select current_user, ..."
[{"current_user": "claude_ro", "read_only": "on"}]
```

## A port open to the internet

```
WARNING: this instance's port is published on every interface.
- tunnel endpoint on the node: 127.0.0.1:5433 (published on every interface: reachable from the internet, ...)

The instance is reachable from the internet. Onboarding still works, but publish the port on 127.0.0.1 in Coolify.
```
