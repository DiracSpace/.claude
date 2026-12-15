# Request flow

## FincaApp

```mermaid
sequenceDiagram
    participant App as Product Frontend
    participant Proxy
    participant Api as Backend API
    participant DB as Database
    App->>Proxy: HTTPS request
    Proxy->>Api: Forwards the request
    Api->>Api: Mediator sends a command or query
    Api->>DB: Repository
    Api-->>App: Response through the Proxy
```

1. **Product Frontend to Proxy.** The app calls only the Proxy.
2. **Inside the Proxy.** It authenticates the caller and routes the request.
3. **Inside the Backend API.** An endpoint sends a command or query through a mediator. A handler applies the business rules and uses a repository.
4. **Jobs.** The Jobs process runs background work against the same database. It is a separate code path from the request.

## Contact form

```mermaid
sequenceDiagram
    actor Visitor
    participant Website
    participant Relay as Relay (Hermes)
    participant Mail as Email provider
    Visitor->>Website: Fills the form
    Website->>Relay: Sends the form
    Relay->>Mail: Sends the email
    Relay-->>Website: Result
```

Details of the checks are in `Personal-Vault/Constelutions/Architecture/`.

## Investigating "operation X"

Find both halves and report them separately:

- the Proxy route and the Backend API endpoint;
- the handler and its repository.
