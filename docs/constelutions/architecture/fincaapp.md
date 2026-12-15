# FincaApp

**FincaApp** is the first large Constelutions product. It is a platform to manage livestock on a farm: animals in pens, feed, health, sales, inventory, money and a calendar. It is multi-tenant. Code is in English. The user interface is in Spanish (Mexico).

## Repository layout

| Folder | Component | Content |
| --- | --- | --- |
| `Backend/` | Proxy, Backend API, Jobs | .NET modular monolith with three processes |
| `Frontend/` | Product Frontend | Flutter app. See `flutter-architecture.md`. |
| `MarketingSite/` | Website | Astro static site |
| `WebMockup/`, `WebMockupV2/` | Mockups | UI ideas. V2 has a widget registry. |
| `Scripts/` | Tooling | Client generation and operations scripts |
| `docs/` | Docs | ADRs and runbooks |
| `CONTEXT.md` | Glossary | The domain language. Authoritative for words. |

## Tenancy

```mermaid
flowchart TD
    Org[Organization] --> Project[Project: a ranch or site]
    Project --> Member[Project member]
    Member --> Role
```

An **Organization** owns **Projects**. A **Project** is one operation, for example one ranch. A **Project member** has a **Role** in a Project. A new person needs an **Invitation**.

## Modules

A **Module** is one bounded context of the Backend. Each has four projects: `Core`, `Application`, `Contracts` and `Api`.

| Module | Always on? |
| --- | --- |
| AccessControl | Yes |
| Planning | Yes |
| Livestock | No. A Project can switch it off (ADR 0004). |
| Inventory | No |
| Finance | No |
| Analytics | No |

A call to a switched-off module returns 403 with the code `module_disabled`.

## Processes

| Process | Role |
| --- | --- |
| **Proxy** (`FincaApp.Proxy`) | The only entry for clients |
| **Api** (`FincaApp.Api`) | The modular monolith |
| **Jobs** (`FincaApp.Jobs`) | Background work with Orbit |

The libraries come from `SDKs`. See `sdks.md`. The request path is in `request-flow.md`.

## Pitfalls

- `Backend/README.md` is partly stale. Use `CONTEXT.md` and the ADRs for words and decisions.
- `Infrastructure.Supabase` and `Infrastructure.Novu` are stubs.
