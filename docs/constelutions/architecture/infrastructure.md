# Infrastructure

The `infra` repository holds the automation scripts and runbooks for the server that runs the Constelutions services. It is public and sanitized. Server detail, runbook content and incident history are in `Personal-Vault/Constelutions/Architecture/`.

## Which tool owns what

| Tool | Owns | Folder |
| --- | --- | --- |
| **Ansible** | Server setup and maintenance | `vps/ansible/` |
| **OpenTofu** | DNS records and Coolify resources | `vps/tofu/`, `fincaapp/tofu/` |
| **Coolify** | Deploys and runs the services as containers | Installed on the server |
| **Runbook** | How the team fixed one problem | `docs/runbooks/<issue>/` |
| **ADR** | One recorded decision | `docs/adr/` |

Use the `tofu` command, not `terraform`.

```mermaid
flowchart LR
    Operator --> Ansible --> Server
    Operator --> OpenTofu
    OpenTofu --> Coolify
    Server --> Coolify
    Coolify -->|deploys| Services[Platform Services and products]
```

## Platform Services

Coolify deploys these shared services. Each has a folder under `vps/tofu/`.

| Service | Purpose |
| --- | --- |
| Authentik | Identity provider |
| Cap | Proof-of-work captcha |
| Hermes | Contact-form relay |
| GlitchTip | Error tracking |
| Garage | Object store |
| Valkey | Shared cache |
| Postgres | Databases |

## Finding a value

1. Read the OpenTofu code in `vps/tofu/` or `fincaapp/tofu/`.
2. Read the compose file of the service in the same folder.
3. Secrets are never in the repository. Report where a secret lives, never its value.

## Pitfalls

- **Plan files hold secrets.** Do not print a plan file.
- **Variables need a redeploy.** A changed Coolify variable takes effect after a redeploy.
- **Runbook first.** Search `docs/runbooks/` before you diagnose a server problem.
