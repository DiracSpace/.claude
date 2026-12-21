# Conformance: OneRoster v1.2

Source: the OpenAPI definitions 1EdTech publishes for the Rostering, Gradebook and Resources services. They are stored in
`eg-automation` as `Core/Python/OneRoster/v1p2/specs/{rostering,gradebook,resources}.json` (regenerated with
`Core/Python/OneRoster/v1p2/specs/build_specs.py`). The operation count is the
`Specification coverage: N of M` line in the run log, 81 at the time of writing.

## Routes

`{instance}/ims/oneroster/{service}/v1p2/{path}` for `rostering`, `gradebook` and `resources`. Gradebook also holds the
assessment operations (`assessmentLineItems`, `assessmentResults`). Query parameters and paging match v1.1.

## Scopes

Each operation lists the scopes that allow it, and **any one is enough**. Rostering:

| Scopes that allow it | Operations |
| --- | --- |
| `roster-core.readonly` or `roster.readonly` | 22 at the time of writing: get and getAll of academicSessions, classes, courses, enrollments, gradingPeriods, orgs, schools, students, teachers, terms, users |
| `roster.readonly` only | 17: every read of records that belong to another (`classes/{id}/students`, `schools/{id}/classes`, `students/{id}/classes`, `terms/{id}/gradingPeriods`, ...) |
| `roster-demographics.readonly` | 2: getAllDemographics, getDemographics |

Gradebook and assessment writes need `gradebook.createput` (PUT), `gradebook.createpost` (POST), `gradebook.delete`
(DELETE); `assessment.createput` and `assessment.delete` for assessments. Reads use `gradebook-core.readonly`,
`gradebook.readonly`, `assessment.readonly`, `resource-core.readonly` and `resource.readonly`. The suite uses the first
scope the definition lists.

## What the suite proves for v1.2

- **Conformance step (every GET operation).** A documented status, a body matching the definition's schema, `X-Total-Count`
  on collections, `Link` and `limit`/`offset` paging. An unknown id answers 404, and an unknown filter field answers 400,
  both with the OneRoster status body (`imsx_codeMajor`, `imsx_severity`, `imsx_description`, `imsx_CodeMinor`).
- **Gradebook step (writes).** PUT answers 201 and replaces on a second PUT; POST answers 201 with `sourcedIdPairs`;
  GET and list-with-filter find the record; DELETE answers 204 and the next GET 404. A category without `title` is refused
  (400 or 422) with a status body. Everything it creates is deleted again, even after a failure.
- **Coverage.** The run logs `Specification coverage: N of M OneRoster v1.2 operations called`, and a test fails when any
  operation is never called. A green run has N equal to M (81 at the time of writing).
- Needs an instance with a class that has a school and a student, to attach gradebook records to (the sample data does).

## Expected error bodies

An error in the log is not always a failure. The suite sends these on purpose: no token (401), another instance (403),
an unknown record (404 `unknownobject`), an unknown filter field (400 `invalid_filter_field`), an invalid PUT
(400 `invaliddata`), and 404s when cleanup deletes what a step already deleted.
