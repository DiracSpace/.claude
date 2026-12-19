# Constelutions (startup): overview

This overview is public and sanitized. It records patterns and where to look, never values. Private detail is in `Personal-Vault/Constelutions/Architecture/` (read it if present).

Constelutions is a small software company. It builds products and websites. The terms used here have definitions in `ubiquitous-language.md`.

## Repositories

| Repository | Role | Look here for |
| --- | --- | --- |
| `FincaApp` | First large product: livestock management | `Backend/`, `Frontend/`, `MarketingSite/`, `docs/adr/`, `CONTEXT.md` |
| `infra` | Automation scripts and runbooks for the server and its services | `vps/`, `fincaapp/`, `docs/adr/`, `docs/runbooks/` |
| `SDKs` | Reusable .NET libraries (Foundation and Orbit) | `libs/`, `claude/` |
| `Hermes` | Email relay for contact forms | `src/`, `docs/adr/` |
| `Helios` | Work-in-progress protection of services against attack payloads | `backend/`, `frontend/`, `specs/` |
| `Constelutions.github.io` | Marketing Website | `src/site/`, `specs/` |
| `blogs` | Blog Website | `src/src/content/blog/` |
| `claude-marketplace` | The team's Claude plugin marketplace. Not cloned by the workspace script. | — |

## Components

There are nine kinds of component. Their boundaries are in `rules/startup/components.md`.

| Component | Folder pattern |
| --- | --- |
| **Product Frontend** | `FincaApp/Frontend`, `Helios/frontend` |
| **Proxy** | `FincaApp/Backend/FincaApp.Proxy` |
| **Backend API** | `FincaApp/Backend/FincaApp.Api`, `Helios/backend` |
| **Jobs** | `FincaApp/Backend/FincaApp.Jobs` |
| **Website** | `Constelutions.github.io`, `blogs`, `FincaApp/MarketingSite` |
| **Relay** | `Hermes` |
| **Platform Service** | Deployed from `infra` |
| **SDK** | `SDKs/libs` |
| **Infra** | `infra` |

## System context

```mermaid
flowchart TD
    Visitor[Visitor] --> Website
    Website -->|contact form| Relay[Relay: Hermes]
    User[FincaApp user] --> Frontend[Product Frontend: Flutter]
    Frontend --> Proxy
    Proxy --> Api[Backend API]
    Api --> DB[(Database)]
    Jobs --> DB
    Api -.->|NuGet| SDK
    Infra -->|provisions and deploys| Platform[Platform Services]
    Platform --> Relay
    Platform --> Proxy
```

## Rules for every repository

- Issues live in GitHub Issues. Use `gh`.
- Create worktrees in `.claude/worktrees/`. Name the folder after the branch, with `-` instead of `/`.
- Read the ADRs in `docs/adr/`. Check the status: proposed or accepted.
- Code and identifiers use English. Visible product text uses Spanish first.
- Trust code and ADRs over older READMEs.

## Topic docs

- **`request-flow.md`:** how a request travels in FincaApp and from a Website.
- **`infrastructure.md`:** which tool owns which part of the server, and where to find a value.
- **`environments.md`:** Local and Production, their tiers, and how a session reaches Production over the private network.
- **`identity.md`:** which component signs people in, and which one checks the result.
- **`captcha-and-email.md`:** the contact-form path from a Website to an email.
- **`fincaapp.md`:** layout, tenancy and modules.
- **`flutter-architecture.md`:** layers of the Flutter apps.
- **`helios.md`:** what Helios is and where to look.
- **`sdks.md`:** Foundation and Orbit.
- **`websites.md`:** the Websites and the wording guide.
- **`ubiquitous-language.md`:** the glossary.
