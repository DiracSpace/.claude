# EdWire components (work world only)

Ignore this file outside the EdWire world (`workspaces.md`).

The EdGraph platform has six kinds of component. Name the kind before reasoning about a file. A logical operation usually exists in more than one kind, and each copy is separate code.

| Component | Folder pattern | Speaks | Owns | Does not own |
| --- | --- | --- | --- | --- |
| **Application** | `frontend/EG.Applications.*` (Vue) | HTTP to one HttpAggregator | UI state, client-side validation | Authorization decisions, data |
| **HttpAggregator** | `backend/EG.HttpAggregators.*` | REST in; gRPC out | Authentication and authorization, composing calls to several services, shaping responses for an Application, **masking secrets before they reach a client** | Business rules, persistence |
| **gRPC Service** | `backend/EG.Services.*` | gRPC in; Kafka events out | Business rules (CQRS commands and queries), the aggregate's data (MongoDB), domain events (outbox → Kafka) | HTTP concerns, UI shape |
| **Package** | `eg-platform-packages-backend` (NuGet), `eg-platform-packages-frontend` (npm) | — | Shared building blocks: mediator/CQRS, Mongo, outbox, Kafka, logging, UJF | Product behavior |
| **Job** | UJF job definitions; `eg-platform-jobs-python`; `Jobs` projects inside services | Temporal | Batch work: lotteries, imports, syncs | Request/response APIs |
| **Infra** | `eg-platform-devops` (GitOps values), `eg-terraform-*` | — | Per-environment configuration, cloud resources, search mappings | Code behavior |

## Boundary rules

- **One `.proto` per consumer.** A `.proto` file is **copied** into every consumer (each HttpAggregator has its own `Proto/v1/`). A contract change means finding and updating every copy.
- **Same name, different component.** "IMS Admin" can mean the `EG.Services.IMSAdmin` gRPC Service, the IMS Admin controllers inside an HttpAggregator, or the `EG.Applications.IMSAdmin` Application. Ask which one when it isn't clear (`terminology.md`).
- **Enrollment is its own repository.** It has its own gRPC Service and HttpAggregator. Core platform code reaches it over gRPC from the Tenant HttpAggregator.
- **Further reading.** For request flow, layering and secrets, read `docs/edwire/architecture/` (`workspaces.md` gives the path).

## OneRoster certification

OneRoster v1.1 and v1.2 conformance, scopes and tokens, the `eg-automation` OneRoster smoke suite and its troubleshooting are in `docs/edwire/certifications/oneroster/` (`workspaces.md` gives the path). Read `README.md` there before changing the OneRoster provider, its scopes, IMS Admin's instances and clients, or the identity seed for the IMS API resource.

- **Prove OneRoster work with the suite.** After a change that can affect OneRoster, run `oneroster-smoke` from `eg-automation` for each version the change touches (`smoke-suite.md`, "Prove a change"). It is also how to find a regression: compare the step table with the last green run.
- **The suite is code to maintain.** Extend it with the change, keep its test double as strict as the provider, and push the `eg-automation` branch before running the job.
- **Private specifics** (the test tenant, connection and data fixes) are in the Vault, never in these docs.

## Changing `eg-platform-packages-backend`

The repository is .NET 10 focused. `main` is the primary line (`10.x`, `net10.0`); .NET 8 (`8.x`, `net8.0`, branch `support/net8`) is extended support that follows afterwards, so services that cannot upgrade yet keep receiving the change.

- **`main` first, always.** Every change, including a new package, is built and PR'd against `main`, and written for .NET 10's latest stable features. Never write it to the .NET 8 feature set, and never start from `support/net8`, even when the consumer you are working for targets `net8.0`.
- **The 8.x line is generated.** The automatic backporter (`backport.yml`) replicates the change for .NET 8. Label the PR `backport/net8`; once it merges, the workflow cherry-picks it onto `support/net8` as a new PR.
- **Happy path.** The `main` PR is approved and merged, the backporter opens the `support/net8` PR, that PR is merged, and the stable `8.x` package is published for the outdated services to use. A `feat**` branch push publishes a release candidate (`X.Y.Z-rc.N`) only for trying a package early; the stable version needs the merges.
- **Wait for the merges before consuming.** A consumer that targets `net8.0` takes the `8.x` package, so it waits for the `main` PR and then the backport PR to merge and publish.
- **Version.** Each package's csproj `VersionPrefix` carries the major of its line (`10.x` on `main`, `8.x` on `support/net8`). The cherry-pick does not carry the net8 differences (target framework, version prefix, package versions pinned for net8) over by itself: they are why a backport conflicts.

### Check the backporter

After the `main` PR merges, check the runs of the workflow that handles the change, `https://github.com/EdGraph-Private/eg-platform-packages-backend/actions/workflows/backport.yml`, for errors. Run `gh` as the repository's account (`repo-config.md`):

```powershell
$env:GH_TOKEN = gh auth token --user <account>; gh run list --repo EdGraph-Private/eg-platform-packages-backend --workflow backport.yml --limit 10
$env:GH_TOKEN = gh auth token --user <account>; gh run view <run-id> --repo EdGraph-Private/eg-platform-packages-backend --log-failed
```

- **A conflict is not an error.** It arrives as a draft PR with the markers committed: resolve it on that branch and mark it ready.
- **An error is.** When the run for the change failed or opened no PR, tell the user and say what the log shows.

### A manual `support/net8` PR

Open one by hand only when:

1. **The backporter cannot handle the change**, and the user has been told a manual process is needed.
2. **The service cannot move to .NET 10 now.** Upgrading raised issues and there is no scope for them, so the user has decided a manual process is needed.

Either way, the user is always told, with the reason. Ask for approval before opening the PR, except when the change is so small that it needs no thorough review (a version bump, a typo, a one-line fix): then open it and report it. A manual PR still follows `main` first: the change lands on `main` before its net8 copy.

### Find a package

To see which packages exist in the EdWire world, list the organization's packages (`GET /orgs/{org}/packages`, [GitHub docs](https://docs.github.com/en/rest/packages/packages?apiVersion=2026-03-10#list-packages-for-an-organization)). The packages are NuGet packages under `EdGraph-Private`:

```powershell
$env:GH_TOKEN = gh auth token --user <account>; gh api -H "X-GitHub-Api-Version: 2026-03-10" "/orgs/EdGraph-Private/packages?package_type=nuget&per_page=100" --paginate --jq ".[].name"
$env:GH_TOKEN = gh auth token --user <account>; gh api -H "X-GitHub-Api-Version: 2026-03-10" "/orgs/EdGraph-Private/packages/nuget/<package>/versions" --jq ".[].name"
```

- **Needs `read:packages`.** A 403 or 404 usually means the account's token lacks that scope or SSO authorization for the organization: tell the user and stop. Never ask for the token.
- **Read the version line.** `10.x` versions come from `main`, `8.x` from `support/net8`, and `-rc.N` versions are release candidates, so pick the stable one that matches the consumer's target framework.
