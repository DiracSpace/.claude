# Environments

This document is public and sanitized. It names the environments and how they are reached, never a hostname, an address or an account. The detail is in `Personal-Vault/Constelutions/Architecture/infrastructure.md` and `Personal-Vault/Constelutions/environments.json`.

| Environment | Tier | Where it runs | What may run there |
| --- | --- | --- | --- |
| **Local** | `local` | This machine | The usual rules |
| **Production** | `production` | The server that Coolify runs on | Read-only, after one approval per session that names it |

There is no staging environment. Every service on the server is production.

## Reaching Production

```mermaid
flowchart LR
    Session[Claude session] -->|remote-env skill| Runner[remote_env.py]
    Runner -->|Tailscale SSH tunnel| Node[Server, a tailnet node]
    Node --> Postgres[(Postgres instance)]
    Store[(OS secret store)] -->|password| Runner
```

- **Tailscale SSH** carries the connection. Your tailnet identity signs you in, so no SSH key or SSH agent is involved.
- **The `remote-env` skill** is the only way a session reaches it. The skill enforces the tier: a production query needs `--approved` and always runs in a read-only database session.
- **Passwords** for the read-only database users live in the OS secret store on each machine, set by the user. They are never in a repository or a descriptor.
- **How each Postgres instance is exposed to the tunnel** is in the Vault note, not here.

## Adding a target

The `onboard-service` skill adds one. It finds the instance on the node, prints a plan, and after the user's yes creates a read-only database user, stores a generated password in the OS secret store, and adds the target to the private `environments.json`. Nobody sees the password.
