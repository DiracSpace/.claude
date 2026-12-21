# Conformance: OneRoster v1.1

Source: the 1EdTech OneRoster v1.1 specification, section 3.6.2 (OAuth 2 bearer token authorization).

## Routes

All services share one base path: `{instance}/ims/oneroster/v1p1/`. Rostering collections: `academicSessions`, `classes`,
`courses`, `demographics`, `enrollments`, `gradingPeriods`, `orgs`, `schools`, `students`, `teachers`, `terms`, `users`,
plus the records that belong to another record, such as `classes/{id}/students` and `schools/{id}/classes`.

Query parameters: `limit`, `offset`, `fields` and `filter` (`field='value'`). A collection answers `X-Total-Count`
and, when there is more, a `Link` header with `rel="next"`.

## Scopes (rostering)

| Scope (under `https://purl.imsglobal.org/spec/or/v1p1/scope/`) | Grants |
| --- | --- |
| `roster-core.readonly` | getAcademicSession, getClass, getCourse, getEnrollment, getGradingPeriod, getOrg, getSchool, getStudent, getTeacher, getUser, and the matching getAll operations |
| `roster.readonly` | All rostering endpoints except the demographics ones (so also every "for another record" read, such as `classes/{id}/students`) |
| `roster-demographics.readonly` | getDemographics and getAllDemographics |

The specification also defines `resource.readonly`, `gradebook.readonly`, `gradebook.createput` and `gradebook.delete`.

The suite requests one token per scope and exercises only what that scope grants. Its test double refuses a call whose
token has the wrong scope, so a wrong mapping fails the run.

## What the suite proves for v1.1

- No token is refused (401), and a token is refused on another instance's route (401 or 403).
- The core collections answer, with paging, a single record, `fields` and `filter` behaving.
- Demographics answer under the demographics scope, and `classes/{id}/students` under `roster.readonly`.
- The v2 CSV export succeeds and its zip conforms to the v1.1 CSV binding (`csv_check.py`, `csv_spec.py`): manifest,
  header order, required and bulk-blank columns, duplicate and dangling `sourcedId`s, parent cycles.
- `truncate` empties the instance and the provider then serves no users.

## What it cannot prove

- It is **not** the official validator. Upload a real export to the 1EdTech validator to certify the CSV binding.
- v1.1 has no machine-readable definition, so there is no per-operation coverage count for v1.1.
