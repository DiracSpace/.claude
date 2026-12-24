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

## Standards versus EdWire's own products

EdWire's own products and the standards they relate to share names and are easy to confuse. In each pair below, the first is **EdWire's proprietary code** and the second is the **standard or certified implementation**. A finding about one says nothing about the other.

| Proprietary (EdWire's own) | Standard / certified implementation | Relationship |
| --- | --- | --- |
| **IMS Admin**: wrapper that handles, automates the provisioning of, and fronts access to OneRoster. Product with its own Application, HttpAggregator controllers and `EG.Services.IMSAdmin` | **OneRoster API**: the IMS Global OneRoster v1.1 implementation EdWire is certified for. Code: `backend/IMS.OneRoster.Api` | IMS Admin manages and gateways to the OneRoster API. It is not the OneRoster API and is not itself certified |
| **Ed-Fi Admin**: proprietary API that handles Ed-Fi instances. Code: `backend/EG.Services.EdFiAdmin/src` | **Ed-Fi ODS/API** (and DMS): the Ed-Fi standard code that EdWire hosts | An Ed-Fi Admin instance or connection is a pointer to a hosted Ed-Fi API. It holds no Ed-Fi standard logic |

| Term | Meaning | Where it lives | Not to be confused with | Aliases |
| --- | --- | --- | --- | --- |
| **OneRoster API** | The certified IMS Global OneRoster v1.1 provider API. EdWire has initial v1.1 support and is a certified provider ([IMS Global certification](https://site.imsglobal.org/certifications/edwire-inc)) | `backend/IMS.OneRoster.Api` | IMS Admin (the proprietary wrapper around it) | OneRoster |
| **IMS Admin** | EdWire's proprietary product that handles, automates the provisioning of, and acts as the gateway to OneRoster | `EG.Services.IMSAdmin`, plus its HttpAggregator controllers and Application | OneRoster API (the certified code); IMS Global (the standards body, which is where "IMS" comes from) | — |
| **Ed-Fi Admin** | EdWire's proprietary product that manages Ed-Fi instances and connections, which point to the Ed-Fi APIs EdWire hosts | `backend/EG.Services.EdFiAdmin/src` | Ed-Fi ODS/API (the hosted standard code) | — |
| **Ed-Fi ODS/API** | The Ed-Fi standard implementation that EdWire hosts. Its code is Ed-Fi's, not EdWire's | Hosted by EdWire (unverified: exact repository and configuration location to confirm) | Ed-Fi Admin | ODS |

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
| **Environment tier** | What a session may do in a Stage and Region: `nonprod` (development, qa) or `production` | access level |
| **Tailnet node** | A machine joined to the Tailscale network (the tailnet), such as a Cloud PC | tailnet machine |
| **Dumps folder** | `<root>/dumps/`, beside the world folders: database dumps and log files for debugging. The user's own files are at its top | dumps |
| **Log export** | Log rows Claude saved with `remote-env`, in `<root>/dumps/remote-env/`. Deleted once the issue is resolved. Not a dump, which is a database's content | log dump, logs file |
| **Target** | One system a session can read in an environment, such as `edwire/qa/logs`. The sdlc plugin calls the same thing a *connection* (`edwire-qa-logs`). Not an Ed-Fi Connection or an IMS Connection | data source, sdlc connection |
