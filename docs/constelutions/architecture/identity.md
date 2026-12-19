# Identity

The `login` role is the identity provider. It is a Platform Service deployed by `deploy`. Its configuration is declared with `iac`. The product behind `login` is in the Vault role map.

| Question | Answer |
| --- | --- |
| Who signs people in? | The identity provider (`login`) |
| Who checks the result in FincaApp? | The **Proxy**. The Backend API does not authenticate. |
| How does the Flutter app sign in? | A standard token-based flow. The protocol is in the Vault. |
| How do new people join? | Through an invitation, in an enrollment flow |
| Where is the enrollment flow declared? | In the `iac` code of the `infra` repository. The folder is in the Vault. |

```mermaid
sequenceDiagram
    actor User
    participant App as Product Frontend
    participant Auth as Identity provider
    participant Proxy
    User->>App: Signs in
    App->>Auth: Token-based sign-in
    Auth-->>App: Token
    App->>Proxy: Request with the token
    Proxy->>Proxy: Checks the token
```

Rules:

- Authentication belongs in the Proxy. Do not add it to the Backend API.
- The Backend README describes an older auth bridge. Use the code and the ADRs.
- Setup steps, stages and operations notes are in `Personal-Vault/Constelutions/Architecture/`.
