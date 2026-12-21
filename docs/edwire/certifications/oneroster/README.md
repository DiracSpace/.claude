# OneRoster certification (v1.1 and v1.2)

Recipe book for proving that the platform's OneRoster provider conforms to the 1EdTech OneRoster specification, and for
finding regressions after a change. Read it before changing anything that touches OneRoster, and use the smoke suite
(`smoke-suite.md`) to prove the change.

| File | Read it when |
| --- | --- |
| `conformance-v1p1.md` | The change touches the v1.1 binding, its scopes or its CSV export. |
| `conformance-v1p2.md` | The change touches v1.2: its three services, error format or paging. |
| `ims-admin-vs-provider.md` | You must decide whether a failure is in IMS Admin or in the provider, or which credential to use. |
| `scopes-and-tokens.md` | A token request fails, a scope is added or renamed, or the provider answers 401 or 403. |
| `smoke-suite.md` | You must prove a change, find a regression, or extend the checks. The suite lives in `eg-automation`. |
| `troubleshooting.md` | The suite or a consumer fails and you have the symptom but not the cause. |

## Where the code lives

| What | Where |
| --- | --- |
| The provider API (v1.1 and v1.2 routes, scope policies, tenant and instance check) | `eg-platform-saas`: `backend/IMS.OneRoster.Api/src/OneRosterProvider.Api` |
| Instances, connections and API clients (the Tenant API side) | `eg-platform-saas`: `backend/EG.Services.IMSAdmin` |
| Tokens, scopes and the IMS API resource | `eg-platform-saas`: `backend/EG.Services.Identity` (seed in `Infrastructure/Seed/Common.cs`, `ApiResourceSeeder.cs`) |
| Database model regression test for both versions | `IMSAdmin.Api.Tests`: `OneRosterModelMetadata_Tests.cs` and `Golden/v1p1.model.txt`, `Golden/v1p2.model.txt` |
| DNS, hostnames and edge routing (hostname level only) | `eg-terraform-cloudflare` |
| The smoke suite and its reusable client | `eg-automation`: `oneroster_smoke/` and `Core/Python/OneRoster/` |
| Private details for the test environments | `Personal-Vault/EdWire/Instances for Testing.md` and `Personal-Vault/EdWire/Architecture/` |

## Core facts

- **Two versions, two shapes.** v1.1 serves everything under `ims/oneroster/v1p1/`. v1.2 has three services, each with
  its own base path: `ims/oneroster/{rostering|gradebook|resources}/v1p2/`.
- **Every route is scoped to a tenant and an instance:** `.../tenants/{tenantId}/instances/{instanceId}/ims/oneroster/...`.
  The token must be issued for that tenant and instance.
- **One token per scope.** The Identity API refuses a `scope` request parameter over 300 characters, and the 13 v1.2
  scopes together are 864 (`scopes-and-tokens.md`, "Known limitation"). The suite asks for one scope per token, and so
  should a consumer that needs many.
- **v1.2 operations name their scopes.** The specification lists the scopes that allow each operation, and the suite
  reads them from the specification's own definitions instead of keeping a second table.
- **Certification is two things.** The smoke suite proves the provider against the specification's definitions. The
  1EdTech validator still has to accept a real CSV export, and the suite says so where it matters (`conformance-v1p1.md`).

## Recipes

- **Prove a change works.** Run the suite for each version the change can affect (`smoke-suite.md`, "Prove a change"),
  and attach the step table and the coverage line to the pull request.
- **Find a regression.** Run both versions, compare the step table with the last green run, and read the first failing
  step's reason (`troubleshooting.md`).
- **Add a check.** Put it in the step that owns the behaviour, give the fake provider the same behaviour, and keep the
  fake strict about scopes (`smoke-suite.md`, "Extend the suite").

## References

- **OneRoster v1.1 final specification** (includes section 3.6.2, OAuth 2 scopes): <https://www.imsglobal.org/oneroster-v11-final-specification>
- **OneRoster v1.2 REST bindings** (the OpenAPI definitions the suite checks against; each page links its JSON definition):
  - Rostering: <https://www.imsglobal.org/spec/oneroster/v1p2/rostering/bind/rest>
  - Gradebook: <https://www.imsglobal.org/spec/oneroster/v1p2/gradebook/bind/rest>
  - Resources: <https://www.imsglobal.org/spec/oneroster/v1p2/resource/bind/rest>
- **Scope identifiers.** They are URNs under `https://purl.imsglobal.org/spec/or/v1p1/scope/` and `.../v1p2/scope/`; the full lists are in `scopes-and-tokens.md`.
- **OneRoster conformance testing** (the CSV validator and reference test sets; may need a 1EdTech membership login): <https://www.1edtech.org/standards/oneroster/conformance-testing>
- **OneRoster v1.1 conformance guide:** <https://www.imsglobal.org/ims-oneroster-v11-final-conformance-guide>
- **OneRoster v1.2 conformance and certification:** <https://www.imsglobal.org/spec/oneroster/v1p2/cert>
