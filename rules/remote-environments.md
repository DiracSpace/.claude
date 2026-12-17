# Remote environments

Reach a world's remote environment only through the `remote-env` skill. It tunnels over Tailscale SSH and asks the database through a driver, with the password taken from the OS secret store. The World bootstrap names the session's environments, and each world's private `Personal-Vault/<World>/environments.json` defines them.

| World | Environment | Tier | Allowed |
| --- | --- | --- | --- |
| Constelutions | Local | `local` | The usual rules |
| Constelutions | Production (the VPS) | `production` | Read-only, after one yes per session that names it. Patching: only the reviewed-script path below |
| EdWire | Development, QA | `nonprod` | Reads without asking. Inserts and updates after a yes for each statement. Never DDL or destructive statements |
| EdWire | Production USC | `production` | Read-only, after one yes per session that names it. Patching: only the reviewed-script path below |

- **Only the runner.** Never `ssh` to a server's public hostname, open a tunnel by hand or run a database client with a password: the runner enforces the tier. The runner also reads a host for the `security` plugin: `inspect` runs fixed read-only probes (no free-form shell), and `push` and `run-script` copy and run a reviewed patch script. Never `scp` or `sudo` by hand.
- **Production approval** comes from the user's message naming the environment, or a yes to a question that names it as production. It covers read-only queries for the rest of the session while it is still in the conversation; ask again once it is not. It never covers a write.
- **Never ask for, read or print a secret.** The user sets a password with `remote_env.py secret set`, in their own terminal.
- **New targets come from the `onboard-service` skill**: a plan, the user's yes, then a read-only user with a generated password nobody sees.
- **Patching a production host** is the one write the runner allows there, and only through `push` and `run-script`. It needs all of: a spec the user approved, a `<script>.review.md` whose hash matches the script and whose verdict is not Blocked, and the user's own current message asking for the patch and naming the environment. A read approval never covers it. Nothing may touch Tailscale or SSH.
- **Never save a production result to a file.** The one exception is the `security` plugin's spec, review and result under `<root>/patches/` (outside every repository, never committed): minimal facts only, such as versions, package names, port numbers and pass or fail. No hostnames, addresses, accounts, secrets or row data.
- **A refusal is final.** Report its reason and ask; never look for another way in.
