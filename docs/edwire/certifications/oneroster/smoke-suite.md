# The OneRoster smoke suite (`eg-automation`)

The suite is the proof tool for OneRoster work. It creates its own instance, tests it through the Tenant API and the
instance's own provider API, and deletes it. It covers v1.1 and v1.2.

- **Repository:** `EdGraph-OSS/eg-automation`. Suite: `oneroster_smoke/` (its README is the reference). Reusable client and
  v1.2 definitions: `Core/Python/OneRoster/`. Tests and the test double: `tests/` (`fake_oneroster_api.py`,
  `fake_oneroster_v1p2.py`, `test_oneroster_*.py`).
- **Never read the repository's `.env`.** Only `.env.example`. The client secret is the only value to keep in a secret store.

## Request credentials from the developer

The suite cannot run without an API client for the Tenant HttpAggregator, and the model must not create one itself. The
job and the suite talk to the platform as that client: it creates and deletes the OneRoster instance and starts the
Data Sync job. Before the first run in a session, ask the developer for:

| Ask for | Why |
| --- | --- |
| The tenant id of the test tenant | `TENANT_ID` |
| An API client id and secret for the Tenant HttpAggregator, in that tenant | `EDGRAPH_CLIENT_ID` and `EDGRAPH_CLIENT_SECRET` |
| That the client has the `OneRoster.Admin` role | It creates and deletes instances and resets data. A client created under a OneRoster instance does not work: it only has provider scopes |
| Which environment to run against | `EDGRAPH_ENVIRONMENT` (`Dev` unless told otherwise) |
| That the client can run Data Sync jobs in the tenant | The suite is a Data Sync Python job. Without it you can run the suite locally but not as the job |

- **Never ask for the secret in chat, and never write it anywhere.** Ask the developer to put it in the job's secret
  store, or in a local `.env` they own. The model does not read `.env`.
- **The same client as `edfi-smoke`** works, so the developer may already have one.
- **If none exists,** the developer creates one in the Tenant API for the test tenant and grants the role. Say what is
  missing and stop; do not try another route.

## Steps

| Step | Proves |
| --- | --- |
| Preflight | The instance is created (sample data, General Purpose tier) and `Provisioned`, with the right version and endpoints |
| Client | A client is created with every scope, and a token for `roster-core.readonly` is issued |
| Data | The provider serves users (after a reset, when asked) |
| Reads | 401 without a token, refusal on another instance, core collections, demographics, `roster.readonly` reads, paging, `fields`, `filter` |
| Conformance | v1.2 only: every GET operation against the definitions |
| Gradebook | v1.2 only: create, read, replace and delete gradebook and assessment records |
| CsvExport | v1.1 only: the CSV export conforms to the binding |
| Truncate | `truncate` empties the instance |
| Cleanup | The client is removed |

A step whose dependency did not pass is `IGNORED`, as is a step that does not apply to the version.

## Run it

- **As a job.** A Data Sync Python job that points at the `eg-automation` branch; the repository's `oneroster_smoke/README.md`
  lists the job settings. **A fix takes effect only after the branch is pushed,** because the job clones it.
- **Locally.** `uv run oneroster-smoke` with a `.env` (see `.env.example`).
- **Variables:** `TENANT_ID`, `EDGRAPH_CLIENT_ID`, `EDGRAPH_CLIENT_SECRET` (a Tenant API machine client with the
  `OneRoster.Admin` role), `EDGRAPH_ENVIRONMENT` (`Dev` default), `ONEROSTER_VERSION` (`v1p1` default or `v1p2`), and the
  optional `ONEROSTER_INSTANCE_ID`, `ONEROSTER_PROVISION_INSTANCE`, `ONEROSTER_DELETE_INSTANCE`, `ONEROSTER_SCHOOL_YEAR`,
  `ONEROSTER_CONNECTION_ID`, `ONEROSTER_PROVISION_TIMEOUT_SECONDS`, `ONEROSTER_RESET_INSTANCE`.
- **Output.** Exit 0 (no step failed), 1 (a step failed), 2 (could not start). Each step ends with one
  `ONEROSTER_SMOKE {json}` line, a table prints at the end, and `result.json` is written. Secrets and tokens are masked.

## Prove a change

1. Pick the versions the change can affect. Provider, scope or Identity changes affect both; v1.2-only routes or schemas
   affect v1.2.
2. Deploy the change to Dev (the suite runs against a deployed environment).
3. Run the job once per version. A change to the suite itself must be pushed first.
4. Accept the change only when every step is `PASSED` (CsvExport on v1.2 and the v1.2 steps on v1.1 are `IGNORED`) and v1.2
   reports every operation called (the coverage line reads N of N).
5. Put the step table and the coverage line in the pull request.

## Find a regression

Run both versions and compare with the last green table. The first `FAILED` step names the area: Client is tokens and
scopes, Reads is routing and authorization, Conformance is response shapes, Gradebook is writes. `troubleshooting.md` maps
the reason text to a cause.

## Extend the suite

- **A new check** goes in the step that owns the behaviour. The v1.2 definitions already know each operation's scopes,
  statuses and schemas; use `ServiceSpec.match(method, path)` to find an operation from a real path.
- **Give the test double the same behaviour,** and keep it strict. It issues tokens that carry their scope and answers 403
  when a call's scope is not one the endpoint allows, so a wrong scope fails the tests.
- **Tests:** from the repository root, with `PYTHONPATH` holding the root and `Core/Python`,
  `python -m unittest discover -s tests`. Then `uv run ruff check`, `uv run ruff format --check` and `uv run ty check`.
  Never run `ruff format` over the whole repository: it rewrites unrelated files.
- **Rules.** Never log a secret or token. Keep step output to one `ONEROSTER_SMOKE` line. Add no dependency without the
  package-install gate.

## Design decisions to keep

- **One token per scope** (see `scopes-and-tokens.md`).
- **No IMS Admin connection test.** It tests with the connection's shared client, not the suite's client, so the suite's own
  steps cover the same ground instead. Details: `Personal-Vault/EdWire/Architecture/OneRoster token mechanics.md`.
- **Self-provisioned and self-cleaning.** The instance is named `oneroster-smoke-<version>` and reused or deleted whoever
  made it, so use that name for nothing else. Smoke clients older than an hour are swept at the start of each run.
