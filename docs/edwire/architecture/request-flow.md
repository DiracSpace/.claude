# Request flow

```
Browser
  └─ Application  (frontend/EG.Applications.*)
       │  HTTPS / REST, bearer token
       ▼
     HttpAggregator  (backend/EG.HttpAggregators.*)
       │  authN/authZ (policy-based), compose calls, map DTOs, mask secrets
       │  gRPC (typed client per service; .proto copied into the aggregator)
       ▼
     gRPC Service  (backend/EG.Services.*)
       │  Api (gRPC endpoint + mapping) → Application/Domain (CQRS command or query handler)
       │  → Infrastructure (MongoDB repository)
       ├─ MongoDB (the service's own data)
       └─ Outbox → Kafka (domain events for other services and jobs)
```

## What each hop is responsible for

1. **Application → HttpAggregator.** The Application calls only its own aggregator. It never calls a gRPC Service directly.
2. **Inside the HttpAggregator.**
   - **Authorization.** The aggregator decides whether the caller may perform the operation.
   - **Composition.** It may call several services for one request, for example a list enriched with tenant names.
   - **Mapping.** It maps gRPC messages to the REST shape the Application expects.
   - **Secret masking.** It masks secret-bearing fields before responding, so the client never receives a raw secret even when the service returned one.
3. **HttpAggregator → gRPC Service.** The aggregator calls through a typed gRPC client. The client is registered in the aggregator's startup, and its address comes from configuration.
4. **Inside the gRPC Service.**
   - The gRPC endpoint maps the request to a command or query.
   - The handler applies business rules and persists through a repository.
   - The handler emits domain events through the outbox.
5. **Asynchronous side effects.** Kafka consumers in other services, and Jobs, react to events. These consumers are a separate code path from the request.

## Enrollment

- **Through the core platform:** the Tenant HttpAggregator in `eg-platform-saas` is a gRPC client of the Enrollment gRPC Service, and serves the Enrollment Admin Application.
- **Through its own aggregator:** the Enrollment HttpAggregator in `eg-platform-enrollment` is also a gRPC client of the same service.
- **Two callers, one contract:** the same Enrollment RPC can therefore be reached through two different aggregators. Check which one the user means.

## Investigating "operation X"

To understand an operation, find **both** halves and report them separately:

- the aggregator controller action and its extension or mapping methods;
- the service RPC method, its command or query handler, and its mapping to the gRPC response.
