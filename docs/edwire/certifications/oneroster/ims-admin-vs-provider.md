
# IMS Admin versus the OneRoster provider

Two components make up "OneRoster" on the platform, and a failure is almost always in exactly one of them. Name the
component before searching the code: it saves reading the wrong half of the repository.

| | **IMS Admin** | **The provider** (`IMS.OneRoster.Api`) |
| --- | --- | --- |
| Its job | Manages instances, connections and API clients; provisions an instance; resets and truncates its data | Answers the OneRoster reads and writes for one instance: rostering, gradebook, resources, CSV export |
| Code | `backend/EG.Services.IMSAdmin` and the Tenant HttpAggregator's OneRoster controllers | `backend/IMS.OneRoster.Api/src/OneRosterProvider.Api` |
| Route shape | Tenant-level: `.../tenants/{tenantId}/...` | Instance-level: `.../tenants/{tenantId}/instances/{instanceId}/ims/oneroster/...` |
| Caller needs | The `OneRoster.Admin` role | A token with a scope the operation allows, issued for that tenant and instance |

"IMS Admin" is also the name of the aggregator's controllers and of the web application; `rules/edwire/components.md`
says to ask which one is meant. How each component is reached, and how the provider checks a token, are private:
`Personal-Vault/EdWire/Architecture/OneRoster IMS Admin vs provider.md`.

## Two clients, two kinds of credential

The suite uses both components, so it holds two credentials. They are not interchangeable.

- **Admin client.** A Tenant API client with the `OneRoster.Admin` role. It creates and deletes instances and clients and
  starts jobs. It cannot call provider routes.
- **Instance client.** Created through an instance's Clients API. Its tokens carry the scopes it was allowed, and the
  provider accepts them for that instance only. It cannot create or delete instances.

## Which component is the problem

| Symptom | Look at |
| --- | --- |
| Instance never reaches `Provisioned`, or create or delete fails | IMS Admin and its jobs |
| Client creation fails, or the token request is refused | IMS Admin (the client), then Identity (the token) |
| Provider answers 401 or 403 with a token that was issued | The provider's token and scope checks, then `scopes-and-tokens.md` |
| A read or write returns the wrong status, body or paging | The provider |
| `resetinstance`, `truncate` or the data-sync job misbehaves | IMS Admin (the command) and the instance's data |
| IMS Admin's own connection test fails | IMS Admin. It is not the suite's check; details in the Vault note |
| A hostname does not resolve, answers the wrong environment or fails TLS | DNS or the edge: `eg-terraform-cloudflare` |
| A path answers 404 or reaches the wrong component | The routing in front of the services, not the services |

Both components are served under one API domain with different path prefixes. The hosts, the prefixes and what routes each
to its component are private, and partly unverified: `Personal-Vault/EdWire/Architecture/OneRoster IMS Admin vs provider.md`. Read it before relying on any routing claim.
