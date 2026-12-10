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
