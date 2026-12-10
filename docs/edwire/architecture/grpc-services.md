# gRPC Services

A gRPC Service (`backend/EG.Services.<Name>`) owns one area's business rules and data. It is reached only over gRPC, from HttpAggregators, other services and Jobs.

## Layering

Most services use these layers:

| Project | Holds |
| --- | --- |
| `*.Api` | gRPC endpoint classes (`Services/V1` or `Grpcx`), mapping to and from gRPC messages (`Mappings`, `Extensions/Mappers`), and the owning `.proto` files |
| `*.Application` | Command and query handlers (CQRS through the shared mediator package) and DTOs |
| `*.Core` | Entities, value objects, and Mongo documents (versioned folders such as `MongoDocuments/v4`) |
| `*.Infrastructure` | Repositories (MongoDB), outbox, external clients, and in some services the handlers |
| `*.Jobs` | UJF workers for the service's jobs, where it has any |

**Variant:** EdFiAdmin puts commands and queries in `*.Domain` and handlers in `*.Infrastructure`. Check the solution file of the service you are in.

Each service is its own solution: `src/*.sln`, `.slnx`, or a `Docker.sln` with central package management (`Directory.Packages.props`).

## Contracts

- **Ownership.** The owning service's `.proto` files are the source. Each consumer keeps a **copy** under its own `Proto/v1/`.
- **The message is not the stored data.** A gRPC response message is shaped by the service's mapping layer, not by the entity. Read the mapper to see what a response really contains.

## Secret handling

Masking secrets for external callers is the HttpAggregator's responsibility. Services differ in what they return over gRPC, so never assume one service behaves like another.

When asked whether an endpoint exposes secrets:

1. Find the aggregator route and check whether its response passes through a masking extension or wrapper.
2. Then read what the service's mapper returns.
3. Report the two halves separately.

Per-service detail is private: `~/Documents/Personal-Vault/EdWire/Architecture/secrets.md`.
