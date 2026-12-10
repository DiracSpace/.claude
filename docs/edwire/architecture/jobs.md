# Jobs (UJF, Temporal, Python)

**UJF (Universal Job Framework)** is the platform's job runner. It is built on **Temporal**. Its packages are `EdGraph.Services.JobsFramework.*` in `eg-platform-packages-backend`, and services host UJF workers for their own jobs.

## Kinds of job

| Kind | Where the code lives | How it runs |
| --- | --- | --- |
| .NET jobs owned by a service | `Jobs` projects inside `EG.Services.*` | Temporal worker in that service |
| Python jobs | `eg-platform-jobs-python/<job>/` | `EG.Services.Python` (in eg-platform-saas) runs a **GitRemote** job spec: it clones `eg-platform-jobs-python` at a **git tag** and runs the job's entry point. The tag is the release. There is no image per job. |

## Python jobs repository

- **No shared code.** Each job folder is self-contained, with its own `pyproject.toml`, lockfile, tests and CI workflow.
- **Lottery jobs feed Enrollment.** They read application data and write placement results back. A change to Enrollment data shapes can break a lottery job.
- **Which version runs.** Look up the job spec's git ref (the tag), not the repository's default branch.

## Investigating a job

1. **Start from the job definition.** Find the job type and spec in the owning service or UJF configuration.
2. **Find the code that runs.** For a Python job, that is the folder at the tag named in the spec.
3. **Trace the inputs and outputs:** the gRPC calls, the storage it reads and writes, and the events it emits.
4. **Look up runtime state in Temporal.** Workflow history is read-only, and access follows the user's environment rules.
