# Infrastructure

The `infra` repository holds the automation scripts and runbooks for the server that runs the Constelutions services. It is public and sanitized. Server detail, runbook content and incident history are in `Personal-Vault/Constelutions/Architecture/`.

**Role words.** These docs name what a tool or service does, never the product behind it. Each role has a key, such as `login`. The product, folder and command behind a key are in the Vault, in `infrastructure.md`, section "Role map". Read it before you work on the server.

## Which tool owns what

| Role | Key | Owns |
| --- | --- | --- |
| **Server configuration tool** | `server-config` | Server setup and maintenance |
| **Infrastructure-as-code tool** | `iac` | DNS records and deployment-platform resources |
| **Deployment platform** | `deploy` | Deploys and runs the services as containers |
| **Runbook** | | How the team fixed one problem (`docs/runbooks/<issue>/`) |
| **ADR** | | One recorded decision (`docs/adr/`) |

The folder and the command of each tool are in the Vault role map.

```mermaid
flowchart LR
    Operator --> ServerConfig[server-config] --> Server
    Operator --> IaC[iac]
    IaC --> Deploy[deploy]
    Server --> Deploy
    Deploy -->|deploys| Services[Platform Services and products]
```

## Platform Services

`deploy` deploys these shared services. Each has a folder in the `iac` code.

| Role | Purpose |
| --- | --- |
| `login` | Identity provider |
| `captcha` | Proof-of-work captcha |
| Hermes | Contact-form relay |
| `errors` | Error tracking |
| `objects` | Object store |
| `cache` | Shared cache |
| `database` | Databases |

## Finding a value

1. Read the `iac` code in the `infra` repository. Its folders are in the Vault role map.
2. Read the compose file of the service in the same folder.
3. Secrets are never in the repository. Report where a secret lives, never its value.

## Pitfalls

- **Plan files hold secrets.** Do not print a plan file.
- **Variables need a redeploy.** A changed `deploy` variable takes effect after a redeploy.
- **Runbook first.** Search `docs/runbooks/` before you diagnose a server problem.
