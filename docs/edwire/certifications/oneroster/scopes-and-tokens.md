# Scopes and tokens

## The scopes

- **v1.1:** `https://purl.imsglobal.org/spec/or/v1p1/scope/` plus `roster-core.readonly`, `roster.readonly`,
  `roster-demographics.readonly`, `resource.readonly`, `gradebook.readonly`, `gradebook.createput`, `gradebook.delete`.
- **v1.2:** `https://purl.imsglobal.org/spec/or/v1p2/scope/` plus `roster-core.readonly`, `roster.readonly`,
  `roster-demographics.readonly`, `resource-core.readonly`, `resource.readonly`, `gradebook-core.readonly`,
  `gradebook.readonly`, `gradebook.createpost`, `gradebook.createput`, `gradebook.delete`, `assessment.readonly`,
  `assessment.createput`, `assessment.delete`.

## Known limitation: the Identity API caps the scope parameter

The Identity API refuses a token request whose `scope` parameter is longer than **300 characters**. The limit is on the
length of the whole space-separated string, not on the number of scopes. It is the identity provider's default, and
Identity does not override it. The log line is "Scope parameter exceeds max allowed length" and the response is
`invalid_scope`.

- **Why it bites OneRoster.** The scope names are long URNs, around 60 to 75 characters each. All 13 v1.2 scopes together are
  864 characters, and even 5 of them go over the limit. About 4 fit in one request.
- **It is checked first.** The client's allowed scopes and the resource's scopes are never looked at, so the failure looks
  like a missing scope when nothing is missing. Check the length before debugging scope data.
- **What we do.** The smoke suite requests one scope per token and uses the token for only the calls that scope grants. A
  consumer that needs several scopes should do the same, or ask for a group that fits in 300 characters.
- **Not fixed in the product.** Raising the limit is an Identity change that has not been made. Until it is, any real
  client that asks for many OneRoster scopes at once will fail the same way.

## Rules that decide whether a token works

1. **The scope must exist and be granted to the client.** The client's `allowedScopes` is set when it is created through
   the instance's Clients API, and the platform's API resource must also list the scope. How the resource, the audience
   and the cache fit together is private: `Personal-Vault/EdWire/Architecture/OneRoster token mechanics.md`.
2. **A `scope` value over 300 characters is refused as `invalid_scope`,** before any scope is checked (see the known
   limitation above). Request one scope per token.
3. **An unknown scope in the OneRoster domain is ignored, not rejected** (a v1.1 conformance requirement). So
   `invalid_scope` means a known scope the client may not have, a non-OneRoster scope, nothing valid left, or rule 2.
4. **The token must be issued for the tenant and instance in the URL.** The provider answers 403 otherwise. Use a client
   created through that instance's Clients API. A client shared by a connection is not one, which is why IMS Admin's own
   instance connection test cannot use the suite's client.

## Timing

- **A new client takes a few seconds to be known,** so its first token requests can answer `invalid_client`. The suite
  retries (up to 20 attempts, 3 seconds apart).
- **A change to the API resource takes a few minutes to show.** Wait before concluding a fix did not work.
