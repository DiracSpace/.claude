# SDKs

This document describes the `SDKs` repository. It holds the reusable .NET libraries of Constelutions.

## What the repository contains

| Folder | Content |
| --- | --- |
| `libs/Foundation/` | Base libraries for every .NET backend. Target framework: `net8.0`. |
| `libs/Orbit/` | A job scheduling and execution engine. Target framework: `net10.0`. |
| `claude/` | Shared Claude rules and skills for C# work |

Each family of libraries is a **package family**. All packages in one family share one version. The version is `VersionPrefix` in the `Directory.Build.props` file of the family.

## Dependency graph

```mermaid
flowchart TD
    FincaApp[FincaApp Backend] --> Orbit
    FincaApp --> Foundation
    Orbit -->|built against a Foundation version| Foundation
    Foundation --> Core
    Foundation --> Mediator
    Foundation --> Application
    Foundation --> EFCore[Infrastructure.EntityFrameworkCore]
    Foundation --> Mongo[Infrastructure.Mongo]
```

Only FincaApp is verified as a consumer. Other consumers are not verified.

## Foundation

| Library | Purpose |
| --- | --- |
| `Core` | Domain base types (`AggregateRoot`, `DomainModel`, `IDomainEvent`), typed exceptions, the `Email` value, pagination |
| `DependencyInjection` | `FoundationBuilder` registers the libraries |
| `Mediator` | Sends requests to handlers |
| `Application` | Abstractions for repository, event handler, event processor and message broker |
| `Infrastructure.EntityFrameworkCore` | `AggregateRootRepository` for relational data |
| `Infrastructure.Mongo` | Repository for MongoDB |

## Orbit

Orbit runs **jobs**. It uses these terms:

| Term | Meaning |
| --- | --- |
| Job | One unit of work with a type |
| JobType | The kind of a job |
| Execution | One run of a job |
| Schedule | When a job runs |
| RetryPolicy | How a failed execution repeats |
| Activity stage | One step in a workflow |

Orbit libraries: `Core`, `DependencyInjection`, `Application`, `Api.Http`, `Infrastructure.EntityFrameworkCore`, `Infrastructure.MemoryEngine`. The `MemoryEngine` keeps the queue in memory.

## Versioning and publishing

- GitHub Actions publishes packages as NuGet.
- A push to `main` that changes a family releases a stable version. The release fails if that version exists.
- A manual run releases a release candidate with the suffix `-rc.<run number>`.
- Foundation publishes before Orbit, because Orbit depends on Foundation.
- Pull requests run a test matrix on .NET 8, 9 and 10.

## Shared Claude content

The folder `claude/skills/` has six skills with the prefix `ctl-`. The folder `claude/rules/` has `csharp-conventions.md`. The `SDKs` repository has no `CLAUDE.md`.
