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
