# Remote environments

Reach a world's remote environment only through the `remote-env` skill. It reaches databases through a Tailscale SSH tunnel and logs over HTTPS, with the password or API key taken from the OS secret store. The World bootstrap names the session's environments, and each world's private `Personal-Vault/<World>/environments.json` defines them.

| World | Environment | Tier | Allowed |
| --- | --- | --- | --- |
| Constelutions | Local | `local` | The usual rules |
| Constelutions | Production (the VPS) | `production` | Read-only, after one yes per session that names it |
| EdWire | Development, QA | `nonprod` | Reads without asking. Inserts and updates after a yes for each statement. Never DDL or destructive statements |
| EdWire | Production USC | `production` | Read-only, after one yes per session that names it |

- **Logs are one query away.** When debugging a deployed service, query its environment's `logs` target before asking the user for a log file.
- **A target is an sdlc connection.** `<world>/<env>/<target>` here and `<world>-<env>-<target>` there are the same system. The runner reads the secret for both; never give one a `.env`.
- **Only the runner.** Never `ssh` to a server's public hostname, open a tunnel by hand or run a database client with a password: the runner enforces the tier.
- **Production approval** comes from the user's message naming the environment, or a yes to a question that names it as production. It covers read-only queries for the rest of the session while it is still in the conversation; ask again once it is not. It never covers a write.
- **Never ask for, read or print a secret.** The user sets a password with `remote_env.py secret set`, in their own terminal.
- **New targets come from the `onboard-service` skill**: a plan, the user's yes, then a read-only user with a generated password nobody sees.
- **Log exports go to `<root>/dumps/remote-env/`,** beside the world folders, and are deleted once the issue is resolved. Production logs may be exported under the approval to read them; this outranks the rule against saving production results in `connections.md`.
- **Never save a production database result to a file.**
- **A refusal is final.** Report its reason and ask; never look for another way in.
- **An MCP server from a Vault plugin is the one other way in,** and the tiers above still apply: on production, reads after the same yes and never a write. Give it a read-only credential where the server offers one.
