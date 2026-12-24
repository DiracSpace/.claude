# Environments and configuration values

`eg-platform-devops` is the GitOps source of truth, reconciled by Argo CD. To learn what value a service uses in an environment, read it there. `appsettings*.json` in the service repository only gives local defaults.

## Layout

```
lifecycles/<stage>/                                  ApplicationSets per stage
environments/<stage>/_base/<service>/values.yaml     values shared by every region of the stage
environments/<stage>/region/<region>/<service>/app.yaml   region-specific overrides
projects/*.yaml                                       Argo projects (groups of services)
```

| Stage | Regions |
| --- | --- |
| development | usc |
| qa | usc |
| production | usc and a second region |

## Finding an effective value

1. **Start from the region file.** Open `environments/<stage>/region/<region>/<service>/app.yaml`. If it sets the key, that value wins.
2. **Fall back to the stage default.** Otherwise the value comes from `environments/<stage>/_base/<service>/values.yaml`.
3. **Secrets are never in this repository.** It holds only references to a secret store. Report the reference name, never a value.
4. **Mind which branch is deployed.** Promotions arrive as pull requests that bump image tags. The deployed version is what is merged into the repository's default branch.

## Legacy

Some services still deploy through the older classic pipelines, whose configuration lives in a separate legacy DevOps repository. If a service has no folder under `environments/`, check there.

## Reaching an environment

A session reaches live data only through the `remote-env` skill, with passwords and API keys from the OS secret store. The policy is in `rules/remote-environments.md`.

| Stage and Region | Tier | What may run there |
| --- | --- | --- |
| development usc, qa usc | `nonprod` | Reads without asking. Inserts and updates after a yes for each statement. Never DDL or destructive statements |
| production usc | `production` | Read-only, after one approval per session that names it |

**Logs** need no server: they are read over HTTPS with a personal read-only key per environment. Stream names and fields: `Personal-Vault/EdWire/Architecture/logs.md`.

**Databases** are not wired up yet. The Cloud PCs run Windows, which can join a tailnet but cannot serve Tailscale SSH. They need the built-in OpenSSH Server, listening only on the tailnet address, and the employer's approval to install Tailscale.
