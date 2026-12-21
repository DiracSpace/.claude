# Troubleshooting OneRoster tokens and the suite

| Symptom | Cause | What to do |
| --- | --- | --- |
| Client step: `invalid_scope` on the first token | The `scope` value is over 300 characters, or the scope is not on the IMS API resource | Request one scope per token. Check the resource lists the scope, and wait out the resource cache |
| `invalid_scope` for one scope only | The client was not allowed that scope, or the scope document does not exist | Compare the client's `allowedScopes` with the scope documents and the resource |
| Two `invalid_client` before the token works | The new client had not reached the identity provider yet | Expected; the suite retries |
| Provider 401 with a valid token | The platform's API resource does not list the requested scope | Add the scope to the resource (seed or one-off update); see `Personal-Vault/EdWire/Architecture/OneRoster token mechanics.md` |
| Provider 403 "not issued for this tenant and instance" | The token was issued for another tenant or instance | Use a client created through that instance's Clients API |
| Provider 403 on one operation only | The token's scope is not one the operation allows | Look up the operation's scopes in the definition and request a scope from that list |
| Preflight fails before creating anything | The connection does not offer what the suite needs to create the instance | Read the failure text; details in `Personal-Vault/EdWire/Architecture/OneRoster IMS Admin vs provider.md` |
| Preflight times out | The instance did not reach `Provisioned` | Read the instance status and the provisioning events |
| IMS Admin's own connection test fails for a managed connection | It does not use the suite's client | Not a suite failure; see `smoke-suite.md` and `Personal-Vault/EdWire/Architecture/OneRoster IMS Admin vs provider.md` |
| Many 404 and 400 lines in a passing log | The suite's negative checks and cleanup | Expected (`conformance-v1p2.md`, "Expected error bodies") |
| The job still shows an old failure after a fix | The job clones the pushed branch | Push, then rerun |

Dev specifics (which connection and tenant the suite uses, data fixes already applied) are in the Vault, not here:
`Personal-Vault/EdWire/Instances for Testing.md`.
