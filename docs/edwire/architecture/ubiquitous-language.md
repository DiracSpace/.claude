# EdWire ubiquitous language

Canonical terms for the EdWire world. The rules for using this glossary are in `rules/terminology.md`.

- **Ambiguous terms.** When a term is listed more than once, ask which one is meant.
- **New terms.** Add new terms only after the user agrees.
- **Aliases** are words the user has used for the term. Map them to the canonical term and restate it once.

## Components

| Term | Meaning | Where it lives | Not to be confused with | Aliases |
| --- | --- | --- | --- | --- |
| **Application** | A Vue frontend for one product or area | `frontend/EG.Applications.*` | An *Enrollment Application* (see the Enrollment table below) | frontend, app, UI, portal |
| **HttpAggregator** | A REST API that authorizes, composes calls to gRPC Services, shapes responses and masks secrets | `backend/EG.HttpAggregators.*` | gRPC Service | the API, the backend, aggregator, BFF |
| **gRPC Service** | Owns one area's business rules and data; reached over gRPC | `backend/EG.Services.*` | HttpAggregator | the service, microservice, backend |
| **Package** | A shared library published as NuGet or npm | `eg-platform-packages-*` | — | lib, shared |
| **UJF** (Universal Job Framework) | The job runner built on Temporal | `EdGraph.Services.JobsFramework.*` | A Temporal workflow you write directly | jobs framework, job engine |
| **Job** | A unit of batch work run by UJF | `Jobs` projects; `eg-platform-jobs-python` | A Kafka consumer | worker, workflow, task |
| **Outbox** | The pattern where a service saves its domain events with its data, then publishes them to Kafka | `EdGraph.Services.Domain.MongoOutbox` | Webhooks | events, CDC |

## Products and their entities

| Term | Context | Meaning | Where it lives | Not to be confused with | Aliases |
| --- | --- | --- | --- | --- | --- |
| **Ed-Fi Connection** | Ed-Fi Admin | Definition of an Ed-Fi ODS/API or DMS endpoint: engine, Ed-Fi version, hosting, allowed tenants, tiers | `EG.Services.EdFiAdmin`: `EdFiConnectionEntity` | IMS Connection | connection, ODS connection |
| **IMS Connection** | IMS Admin | Aggregate root with typed details (Ed-Fi ODS/API, OneRoster API, SQL Server, PostgreSQL) whose metadata entries can be flagged as secret | `EG.Services.IMSAdmin`: `Entities/V1/Connections/Connection` | Ed-Fi Connection | connection |
| **Instance** | Ed-Fi Admin / Instances | A provisioned Ed-Fi ODS instance assigned to a tenant (unverified: `EG.Services.Instances` also stores credentials) | `EG.Services.Instances`, Ed-Fi Admin instance models | Tenant | ODS, instance |
| **Client** | Identity / IMS Admin | An OAuth client with secrets, used by integrations to call the platform | IMS Admin `Clients`, Identity `ApiClient` | Application | API client, credentials |
| **Tenant** | Platform | A customer organization; scopes data and access | `EG.Services.Tenant` | Instance | customer, district, org |
| **Tier** | IMS Admin / Ed-Fi Admin | A classification carried by connections and instances (unverified: exact meaning to confirm) | Connection models; IMS Admin `Tiers` | Stage | — |

## Enrollment

These entries are unverified: they were inferred from the proto file names (`registrations`, `applicationrounds`, `programs`, `pathways`, `feederpatterns`, `schools`, `students`). Confirm them with the user, then remove this note.

| Term | Meaning | Not to be confused with | Aliases |
| --- | --- | --- | --- |
| **Registration** | A family's request for a seat in a program (a record, not a frontend) | Application (component); Registration product in eg-platform-saas | application, enrollment application |
| **Application Round** | A window in which Registrations are accepted and then lotteried | — | round, cycle |
| **Program / Pathway** | What a student applies to, and the progression path it belongs to | — | — |
| **Feeder Pattern** | Which schools feed into which; affects priority | — | — |
| **Lottery** | A Job that assigns seats for an Application Round | — | lottery run, draw |

## Environments

| Term | Meaning | Aliases |
| --- | --- | --- |
| **Stage** | development, qa or production | env, environment |
| **Region** | Deployment region within a stage (for example usc) | location |
| **Lifecycle** | The devops folder that defines the ApplicationSets for a stage | — |
