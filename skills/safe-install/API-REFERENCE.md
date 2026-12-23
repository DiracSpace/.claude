# API reference — safe-install

The shapes below were observed in December 2026. The trimmed real answers in [`tests/fixtures/`](./tests/fixtures/) are what the tests replay. Only `{ecosystem, name, version}` is ever sent: never a lockfile, a path or a project name.

## cve.now (primary)

Docs: <https://cve.now/agents.md> and <https://cve.now/openapi.json>, operation `check_stack`. No key is needed. Without a key, one IP may send 150 requests a minute to `/api/v1`. A 429 carries `Retry-After` in seconds.

`POST https://cve.now/api/v1/check` takes at most 10,000 packages per call:

```json
{"packages": [{"ecosystem": "npm", "name": "lodash", "version": "4.17.20"}]}
```

Accepted ecosystems are `npm`, `pypi`, `nuget`, `go`, `maven`, `crates.io`, `rubygems`, `packagist` and `hex`. **Pub and PowerShell are not accepted.** A package in another ecosystem is listed under `unsupported` with `state: unsupported_ecosystem`, and the call still succeeds.

The answer, trimmed:

```json
{
  "checked": 2,
  "affected": [
    {
      "id": "CVE-2021-23337",
      "title": "Command Injection",
      "rating": "high",
      "malicious": false,
      "advisories": ["GHSA-35JH-R3H4-6JHM"],
      "fixed": ["4.17.21"],
      "package": {"ecosystem": "npm", "name": "lodash", "version": "4.17.20"}
    }
  ],
  "unsupported": [{"ecosystem": "Pub", "name": "http", "version": "1.2.2", "state": "unsupported_ecosystem"}]
}
```

- `rating` is `critical`, `high`, `medium`, `low` or `unrated`. Malware is always `critical`.
- Malware is marked by `malicious: true` or by a `MAL-` id in `advisories`. One case was seen where GitHub's "Malicious Package" advisory carried `malicious: false`, while its `MAL-` sibling was flagged correctly.
- `complete`, `counts` and `packages` (one row per version, with `advisoryState` and `recentRelease`) are documented, but were absent from the answers seen. When `packages` is present, a row whose `advisoryState` is `unconfirmed` or `not_indexed` is asked again at OSV. A row with `recentRelease: false` means the version is over 30 days old, so its registry date is not fetched.

## OSV (fallback, and the only source for Pub)

Docs: <https://google.github.io/osv.dev/api/>. No key is needed, and no rate limit is published.

`POST https://api.osv.dev/v1/querybatch`:

```json
{"queries": [{"package": {"ecosystem": "npm", "name": "lodash"}, "version": "4.17.20"}]}
```

The answer comes in input order, with ids only: `{"results": [{"vulns": [{"id": "GHSA-35jh-r3h4-6jhm", "modified": "..."}]}, {}]}`. A result with `next_page_token` is sent again with `page_token`.

- Ecosystem names are `npm`, `PyPI`, `Pub` and `NuGet`. **The PowerShell Gallery is not covered.**
- `MAL-*` ids are OpenSSF malicious-package reports. They count as malware without a further request.
- Severity comes from `GET https://api.osv.dev/v1/vulns/{id}`, in `database_specific.severity` (`CRITICAL`, `HIGH`, `MODERATE`, `LOW`). It is cached by id and `modified`. An id without one counts as `unknown` and is reported as a warning.

## Registries (publish dates for the cooldown)

| Ecosystem | Request | Field |
| --- | --- | --- |
| npm | `GET https://registry.npmjs.org/{name}` (scoped: `@scope%2Fname`) | `time["{version}"]` |
| PyPI | `GET https://pypi.org/pypi/{name}/{version}/json` | earliest `urls[].upload_time_iso_8601` |
| Pub | `GET https://pub.dev/api/packages/{name}` | `versions[]` with matching `version`, then `published` |
| NuGet | `GET https://api.nuget.org/v3/registration5-gz-semver2/{lowercase id}/index.json` (gzip) | `items[].items[].catalogEntry.published`; a page without `items` is fetched from its `@id` |
| PSGallery | `GET https://www.powershellgallery.com/api/v2/Packages(Id='{name}',Version='{version}')` (Atom XML) | `<d:Published>`, in UTC without an offset |

NuGet asks every feed of the project in order. For a lockfile (the hook, `check`, `/safe-install-unblock`) they come from the lockfile's own project: the sources of `obj/project.assets.json`, else the `nuget.config` files above the lockfile (the user's first, then each folder down; `<clear/>` stops inheritance). `check-package` and a package command use the working folder's. With none, or only local folders, the public feed alone. Only https feeds count, and plain http only for the loopback; a registration service the feed names at any other address is not followed. A private feed is asked `GET {service index}`, then `{RegistrationsBaseUrl/3.6.0 (or 3.4.0, or unversioned)}/{lowercase id}/index.json`. The first feed that has the version gives the date, and the verdict's `served_by` names its host. No credential is sent, and a feed URL is used without its user, password or query. A feed that answers 401 or 403 is reported as `{host} requires authentication`; a name no feed knows as `no such package on any feed (asked: ...)`. A name the public registry answers 404 for is not sent to cve.now or OSV: the verdict warns that it got no malware or CVE check. The public registry is still asked for that name once, to learn that it is private; only `trust --private` sends it nowhere.

A year of 1900 or earlier is a placeholder for an unlisted version, and counts as "no date". A date is cached once read, because it never changes.
