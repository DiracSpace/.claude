---
name: cpm-setup
description: Converts one .NET service's .csproj files to NuGet Central Package Management. Scans for PackageReference Version attributes, writes Directory.Packages.props and Directory.Build.props at the service root, and strips every Version attribute. One service per run.
---

This skill centralizes NuGet package versions for **one .NET service** into a `Directory.Packages.props`
file, per [Microsoft's Central Package Management](https://learn.microsoft.com/en-us/nuget/consume-packages/central-package-management).

It also patches every Dockerfile under the target root to `COPY` the two props files into the
image before `dotnet restore`/`build` runs — without that, a Docker build fails once `Version`
attributes are stripped from `PackageReference` items, because MSBuild inside the container can
no longer see where the version comes from.

You point it at one service's root directory — a nested `src/` layout, or a flat one at the service's own root — and it converts only the `.csproj` files under that root.

The mechanical work is three Python scripts in `scripts/`; your job is to run them in order and relay their output.

End state: `Directory.Packages.props` and `Directory.Build.props` at the service root, every `PackageReference` under it stripped of its `Version` attribute, each Dockerfile patched, and a build verified — or the exact reason it could not be.

## Ground rules

1. **Per-service only.** Never scan or write outside the `--root` the user gave, and never touch a repo-root `Directory.Packages.props` — this skill does not create one. Run it again, pointed at another service, to convert that one.
2. **Props files belong beside the `.sln`/`.slnx`, not under `src/`.** With a nested `src/` layout, `--root` is the directory holding the `.sln`/`.slnx`, even though the `.csproj` files live under `src/`. A `src/` subdirectory as `--root` writes both props files one or more levels too deep.
3. **Highest version wins, and there is no `VersionOverride`.** Where two `.csproj` files under the root reference different versions of a package, the centralized entry takes the higher one and **every** `Version` attribute on that package is stripped. Some projects are silently bumped past what they were last built against; the tooling reports every bump, and Step 5 is what catches the fallout.
4. **`--force` overwrites `Directory.Packages.props` in full, and never merges.** A version hand-edited into that file after an earlier run is discarded and recomputed from the current `.csproj` state. Warn the user before suggesting `--force` on an already-configured service.
5. **GitHub Packages auth is out of scope.** A 401/403 on restore, or a missing Docker build token, is a machine-auth problem. Point the user at their credential setup; never automate it here.
6. **Never unify `TargetFramework`s.** Stragglers on net5.0/net6.0/netcoreapp3.1 are left alone — CPM applies regardless of target framework.
7. **Never hand-edit `Directory.Packages.props`, `Directory.Build.props`, or any `.csproj`.** Always go through `scripts/apply-cpm.py`, so the change is reproducible and reported.

## Execution Steps

Run the following steps **in order**.

### Step 1 — Determine the target service root

Ask the user which service to convert if it isn't obvious from context, and get the path to that
service's root directory. Confirm the directory contains `.csproj` files before continuing.

**The root must be the directory containing the service's `.sln`/`.slnx` file — not the directory
the `.csproj` files happen to live in.** Many services nest their `.csproj` files under a `src/`
subdirectory while the `.sln`/`.slnx` sits one level above it. `Directory.Packages.props` and
`Directory.Build.props` belong alongside the `.sln`/`.slnx`, per Microsoft's Central Package
Management convention — never under `src/`. Locate the `.sln`/`.slnx` first and pass *its*
directory as `--root`; every script here scans recursively, so `.csproj` files nested under `src/`
are still found and converted correctly.

### Step 2 — Run the scan script (read-only)

The script lives in `scripts/`, beside this `SKILL.md` file:

```
scripts/scan-packages.py
```

Run it from the **current working directory of the session**, substituting `{path-to-skill}`
with that directory:

```bash
uv run --no-project "{path-to-skill}/scripts/scan-packages.py" --root "{service-root}"
```

- Exit code **0** → prints one JSON document describing every package, the version each
  `.csproj` currently uses, the resolved (highest) version, any bumps, any casing variants, and
  any `warnings` for `PackageReference` forms the tooling can't safely rewrite.
- Exit code **1** → `--root` isn't a directory, or no `.csproj` files were found under it. Report
  the stderr message and stop.

### Step 3 — Relay the scan to the user

Summarize for the user, in plain language:

- How many `.csproj` files and packages were found.
- Every package that will be **bumped** (old version → resolved version), grouped by `.csproj`.
- Any `warnings` entries verbatim (these `PackageReference` lines will be left untouched).
- Whether `idempotency.already_centrally_managed` is `true` — if so, tell the user a second run
  will be a safe no-op unless they want to regenerate with `--force` (step 4).

Ask for confirmation before mutating anything, since bumps can change build behavior.

### Step 4 — Run the apply script

The script lives in `scripts/`, beside this `SKILL.md` file:

```
scripts/apply-cpm.py
```

Run it from the **current working directory of the session**, substituting `{path-to-skill}`
with that directory:

```bash
uv run --no-project "{path-to-skill}/scripts/apply-cpm.py" --root "{service-root}"
```

- Already configured and no regeneration requested → the script prints a no-op message and
  exits 0. Nothing changes.
- User explicitly wants to regenerate an already-configured service (e.g. new packages were
  added since the last run) → re-run with `--force`:

  ```bash
  uv run --no-project "{path-to-skill}/scripts/apply-cpm.py" --root "{service-root}" --force
  ```

- To preview without writing anything, add `--dry-run` to either invocation above.

The script prints one `BUMPED …` line per version bump, one `Stripped Version from N
PackageReference(s) in …` line per modified `.csproj`, one `Patched Dockerfile: …` line per
Dockerfile it added the props `COPY` to (skipped silently if a Dockerfile already has it), any
`WARNING: …` lines for entries it left untouched, and a final summary block ending in a
`Dockerfiles patched: N` count. **Exit code 1** means a hard failure (bad `--root`, no `.csproj`
found, or an unrecoverable file-write error) — report the stderr output verbatim and stop; do not
attempt to hand-fix the partial state yourself.

### Step 5 — Verify

The script lives in `scripts/`, beside this `SKILL.md` file:

```
scripts/verify-build.py
```

Run it from the **current working directory of the session**, substituting `{path-to-skill}`
with that directory:

```bash
uv run --no-project "{path-to-skill}/scripts/verify-build.py" --root "{service-root}"
```

This runs two independent stages and reports pass/fail for each:

1. **`dotnet restore` + `dotnet build --no-restore`** against `{service-root}` — proves the
   highest-version resolution didn't break the managed build.
2. **`docker build`** against every Dockerfile found under `{service-root}`, using `{service-root}`
   itself as the build context and a `FEED_ACCESS_TOKEN` build-arg (resolved via
   `--feed-access-token`, `gh auth token`, or an interactive prompt — see the Docker stage details
   below). This is the stage that actually proves the Dockerfile patch in step 4 works — a clean
   `dotnet build` on the host does **not** by itself confirm the container image still builds.

The Docker stage distinguishes two kinds of gap:

- **Environment gap → SKIPPED (not a failure):** the `docker` CLI/daemon isn't available, or there
  are zero Dockerfiles under `{service-root}`. Nothing to build here has no bearing on CPM.
- **Missing token → prompt, then FAILED if still unresolved:** if `--feed-access-token` wasn't
  passed and `gh auth token` didn't resolve one, the script prompts interactively (hidden input).
  Only when no terminal is available (e.g. CI) or the prompt is left blank does this stage report
  FAILED — rather than silently skipping the one stage that actually proves the Dockerfile patch
  works.

Images built for verification are removed afterward unless `--keep-images` is passed. Exit code is
**1** if any stage failed (including a missing-token Docker stage); **0** if every stage that ran
passed and any environment-gap skips don't count against it.

Report pass/fail/skipped for both stages. A clean run means the highest-version resolution didn't
break anything, on the host or in the container. If either fails, read [TROUBLESHOOTING.md](./TROUBLESHOOTING.md) before
assuming the skill itself is broken — it maps every warning and failure these scripts emit to
the human step that clears it.
