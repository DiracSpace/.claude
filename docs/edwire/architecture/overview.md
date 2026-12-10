# EdWire / EdGraph: overview

This overview is public and sanitized: it records patterns and where to look, never values. Private detail is in `~/Documents/Personal-Vault/EdWire/Architecture/` (read it if present).

## Repositories

| Repository | Role | Look here for |
| --- | --- | --- |
| `eg-platform-saas` | Core platform monorepo: most gRPC Services, the main HttpAggregators and the Applications | `backend/EG.Services.*`, `backend/EG.HttpAggregators.*`, `frontend/EG.Applications.*`, `docs/adr/`, `infra/` (local docker stack) |
| `eg-platform-enrollment` | Enrollment product: its own gRPC Service, HttpAggregator and Application, laid out the same way | `backend/EG.Services.Enrollment`, `backend/EG.HttpAggregators.Enrollment`, `frontend/EG.Applications.Enrollment` |
| `eg-platform-jobs-python` | Self-contained Python jobs run by UJF; lotteries feed Enrollment | One folder per job, each with its own `pyproject.toml` |
| `eg-platform-packages-backend` | Shared NuGet packages | `EdGraph.Services.Domain.*` (mediator, Mongo, outbox, Kafka), `EdGraph.Services.JobsFramework.*` (UJF) |
| `eg-platform-packages-frontend` | Shared Vue components and layouts | `src/components`, `src/layouts` |
| `eg-platform-devops` | GitOps source of truth (Argo CD) for every environment | `environments/<stage>/…` (see `environments.md`) |
| `eg-terraform-elasticcloud` | Elastic Cloud deployments, ILM and **index mappings** | `index_templates.tf` (see `search.md`) |
| `eg-terraform-cloudflare` | DNS, WAF, tunnels | — |
| `eg-claude-marketplace` | The team's Claude Code plugin (`edgraph:*` skills) | `plugins/edgraph/` |
| `eg-api-specs` | OpenAPI specs and SDK generation | — |
| `eg-product-specs` | Product and spec handoff | — |
| `eg-docs-private` | Internal docs site | — |
| `EG.Main` | Legacy core repository on Azure DevOps; still used for scripts and seeding | `scripts/`, `seeding/`, `documentation/` |
| `eg-automation` | Open-source Python automation that runs against the platform's API and services | One folder per automation |

## Components

There are six kinds: Application, HttpAggregator, gRPC Service, Package, Job and Infra. Their responsibilities and boundaries are in `rules/edwire/components.md`.

## Products (bounded contexts)

Each product usually spans one Application, controllers in one or more HttpAggregators, and one or more gRPC Services:

- Ed-Fi Admin
- IMS Admin
- DataSync
- Analytics
- Forms
- Validations
- Registration
- State Reporting
- Enrollment
- Identity, Tenant and Settings, which are platform-wide

The same word can mean different things in two products. Check `ubiquitous-language.md`.

## Topic docs

- **`request-flow.md`:** how a request travels from browser to database.
- **`http-aggregators.md`:** what each aggregator serves, and where its gRPC clients are registered.
- **`grpc-services.md`:** service layering, CQRS, protos, and secret handling.
- **`jobs.md`:** UJF, Temporal, and Python jobs.
- **`environments.md`:** how to find the value a setting has in Dev, QA or Prod.
- **`search.md`:** Elastic index mappings.
- **`ubiquitous-language.md`:** the glossary.
