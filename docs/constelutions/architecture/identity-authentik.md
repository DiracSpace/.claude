# Identity with Authentik

**Authentik** is the identity provider. It is a Platform Service deployed by Coolify. Its configuration is declared with OpenTofu.

| Question | Answer |
| --- | --- |
| Who signs people in? | Authentik |
| Who checks the result in FincaApp? | The **Proxy**. The Backend API does not authenticate. |
| How does the Flutter app sign in? | OIDC with PKCE |
| How do new people join? | Through an invitation, in an enrollment flow |
| Where is the enrollment flow declared? | `infra/fincaapp/tofu` |

```mermaid
sequenceDiagram
    actor User
    participant App as Product Frontend
    participant Auth as Authentik
    participant Proxy
    User->>App: Signs in
    App->>Auth: OIDC with PKCE
    Auth-->>App: Token
    App->>Proxy: Request with the token
    Proxy->>Proxy: Checks the token
```

Rules:

- Authentication belongs in the Proxy. Do not add it to the Backend API.
- The Backend README describes an older auth bridge. Use the code and the ADRs.
- Setup steps, stages and operations notes are in `Personal-Vault/Constelutions/Architecture/`.
