# Constelutions components (startup world only)

Ignore this file outside the Startup world (`workspaces.md`).

Constelutions code has nine kinds of component. Name the kind before you reason about a file. A logical operation can exist in more than one kind, and each copy is separate code.

| Component | Folder pattern | Speaks | Owns | Does not own |
| --- | --- | --- | --- | --- |
| **Product Frontend** | `FincaApp/Frontend`, `Helios/frontend` (Flutter) | HTTPS to one Proxy or API | Screens, client state, client validation | Authorization decisions, data |
| **Proxy** | `FincaApp/Backend/FincaApp.Proxy` | HTTPS in, HTTP out | Authentication, routing | Business rules |
| **Backend API** | `FincaApp/Backend/FincaApp.Api`, `Helios/backend` | HTTP in, database out | Business rules, data | Authentication in FincaApp |
| **Jobs** | `FincaApp/Backend/FincaApp.Jobs` | Workflows, schedules | Background work | Request and response APIs |
| **Website** | `Constelutions.github.io`, `blogs`, `FincaApp/MarketingSite` (Astro) | HTTPS to a Relay | Public pages, wording | Form processing |
| **Relay** | `Hermes` | HTTPS in, third-party APIs out | Checks and sending for contact forms | Page content |
| **Platform Service** | Deployed from `infra` | Its own protocol | Shared capabilities | Product behavior |
| **SDK** | `SDKs/libs` | NuGet | Shared building blocks | Product behavior |
| **Infra** | `infra` | Provisioning tools | The server, DNS, deployed services | Application code |

## Boundary rules

- **One Proxy in front of one Backend API.** A client calls the Proxy. It never calls the Backend API directly.
- **Generated clients.** The Flutter apps use an API client generated from OpenAPI. Regenerate it. Do not edit it.
- **Same name, different component.** "Jobs" can mean the FincaApp Jobs process or an Orbit Job. "Project" can mean a FincaApp Project or a deployment-platform project. Ask (`terminology.md`).
- **Code beats README.** Several READMEs have drifted. Read the code, the ADRs and `CONTEXT.md` first.
- **Private detail.** Security and operations detail is in `Personal-Vault/Constelutions/Architecture/`. Read it when it exists. Never copy it into a public repository, a commit message or a pull request.
- **Further reading.** `docs/constelutions/architecture/overview.md` lists the topic documents.
