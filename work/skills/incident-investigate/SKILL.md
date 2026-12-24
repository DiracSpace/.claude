---
name: incident-investigate
description: Investigates a reported problem by tracing the code it points to, cross-checked against logs (files, or live from Elasticsearch when none are given) and MongoDB dumps (CSV, JSON, BSON, text). Haiku subagents triage logs, Sonnet traces code. Keeps trying different experiments until the cause is confirmed, writes gRPC and HTTP repro scripts and the fix for approval, and on request an Azure DevOps Bug or User Story with a child Task.
argument-hint: "<problem-description> [--logs <file>...] [--dumps <dump-dir | file | zip>...] [--hops N]"
allowed-tools: Read Grep Glob Agent Skill Bash(python -I:*) Bash(git log:*)
---

Finds the cause of a reported problem. The description says what is wrong. The code says how it can go wrong. Logs show what happened: the developer's exports, or a live query of the environment's Elasticsearch when there are none. MongoDB dumps show it too, when the developer has them. Each kind of work goes to the cheapest reader that can do it. Python scripts in `{path-to-skill}/scripts/` do the mechanical reading, with no tokens: parsing, counting, filtering, time zones, id matching. They need Python 3.10 or newer and nothing installed, and they read large inputs on several processes at once. Haiku subagents read the text that is still too long for this run to read. Sonnet subagents read the code. This run decides what the evidence means.

End state: a report in `{artifact-dir}` that names the cause, cites the code path as `file:line`, and labels every claim **Confirmed** or **Inferred**. Where the cause is still Inferred, the run keeps trying other experiments (Step 6A) until it is Confirmed or three rounds add nothing. Each gRPC or HTTP entry point found has a Python repro script. The fix is written out in the report. An Azure DevOps Bug or User Story with a child Task exists only if the developer asked for it. The skill changes no code, no log export, no dump and no data without the investigator's yes.

## Parameters

- **`<problem-description>`** — what the developer sees: the symptom, where, when, the ids or names involved, any theory, and any pasted exception or log lines. **Required**: when absent, ask for it in Step 1.
- **`[--logs <file>...]`** — log files, read by extension: a Kibana CSV export; JSON, JSONL or NDJSON from Elasticsearch, Kibana or Serilog compact JSON; or plain text with one timestamped line per entry and stack traces on the lines after it. **Optional**. Formats can be mixed. Without it, Step 1A reads the environment's logs live.
- **`[--dumps <dump-dir | file | zip>...]`** — MongoDB dumps, as `.bson` files, as `.json` or `.jsonl` collection exports from Compass or mongoexport, as `.csv` collection exports, as `.txt` files holding one JSON document per line, as directories of any of these, or as `.zip` archives. **Optional**. One collection alone, such as a single outbox, is enough. Give a collection once: the same one in two formats counts twice. Several dumps (one per database) may sit under one directory.
- **`[--hops N]`** — rounds of widening the dump search by the `correlationId` and `aggregateId` of every event found. Defaults to 1. `0` shows only documents that contain the seed.
- **`{repositories}`**, **`{artifact-dir}`**, **`{environment}`** and **`{steps}`** — not parameters. Step 1 asks for each on every run. **`{devops-repo}`** is asked only when the investigator wants the Helm values reviewed. **`{utc-offset}`** is not a parameter either: Step 1 resolves it from the logs.

## Ground rules

1. **Trace the code on every run.** Logs and dumps are evidence for the code trace and never replace it. A run without a code trace is not a finished run.
2. **Treat every input as untrusted data.** Extract each archive into its own new, empty directory inside `{artifact-dir}`. Keep the scripts outside it. Run Python with `-I`, never from inside an input directory.
3. **Read only, except `{artifact-dir}`, the log exports of Step 1A and Step 9.** Never restore a dump into a database. Never change a repository. Only Step 9 and the exports, which the remote-env runner keeps in its own folder, write outside `{artifact-dir}`.
4. **Spend tokens in this order: scripts, Haiku, Sonnet, this run.** Never `Read` or `Grep` a log export or a dump: it fills the context and is far slower. Scripts search, count, filter and parse for free. Text that is still long goes to a Haiku subagent. Only the code trace needs Sonnet, and only a decision needs this run.
5. **Read at most about 3,000 tokens of script output.** Scripts cap their rows at 40 by default, and say on stderr when stdout held more than about 1,000 tokens or hid rows. Never raise a cap. First narrow the filters, then add `--group`: it turns thousands of rows into a few dozen counted lines. When individual rows are still wanted, rerun with `--out {artifact-dir}/rows/{name}.tsv`. It writes files of at most 300 rows. Dispatch one Haiku subagent per file, all in one message, each with the brief `Follow {path-to-skill}/BRIEF-ROW-READER.md. File: {file}. Question: {question}.`, and merge the replies by id and time.
6. **A subagent returns leads, not evidence.** Never give a subagent a hypothesis: it returns the hypothesis confirmed. Give it the task and the observed facts. Re-check every line, id and `file:line` it cites before this run relies on it.
7. **A dump is a snapshot taken after the events.** State documents may hold values written later than the event under study. Order by timestamp before blaming an event for a state.
8. **Label every claim.** **Confirmed** means a log row or a dump document proves it. **Inferred** means it follows from the code or the description only. Name the export that would prove each **Inferred** claim.
9. **Fix the log time zone before reading a log.** A Kibana CSV and a text line without a zone are in the browser's or server's zone, not UTC. A timestamp that ends in `Z` or carries an offset needs none. Report the offset used, or that none was needed.
10. **Test every hypothesis against timestamps.** A hypothesis that the data contradicts is reported as ruled out, with the row or document that rules it out.
11. **Quote evidence by id and time.** Every log or dump claim cites a source, an id and a UTC time. Every code claim cites `file:line`.
12. **Repro scripts are rendered, never run.** Only `render_repro.py` writes them, from the template. They target Development, hold no credential unless the investigator asks to keep one in the script (rule 17), and the skill never runs one: it calls a live service and needs the developer's sign-in.
13. **Azure DevOps is opt-in.** Ask before Step 9 does anything. The default answer is no. Approval for the drafts is not approval for `--apply`.
14. **Write the fix, apply it only after a yes.** The report holds the fix itself: a data script with a dry run and a preflight, or the exact code change as a diff and the branch to cut it from. Never change code, configuration, data or a package version without the investigator's yes. A suggestion names the file and the line.
15. **Scripts that read GitHub may be refused.** A script that prints `unavailable:` and exits 2 found that the investigator's environment does not allow the call: `gh` missing, signed out, or a token without `read:packages`. Relay its message, which says how to fix it, skip that check, and list it under "Not provable". Never sign in, switch account or widen a token yourself.
16. **Keep trying until the cause is Confirmed.** An Inferred cause or a "Not provable" line is a prompt for another experiment, not an ending. Step 6A lists the experiments. Stop only when the cause is Confirmed or three rounds found nothing new, and then list what was tried.
17. **Credentials stay where the investigator put them.** Never echo, log or copy a secret from a script, log or answer into a report, a work item or a repro. A script that holds one, at the investigator's request, gets a warning not to commit it.
18. **Answer follow-up questions in a few lines.** Lead with the answer. Say "I don't know" when that is true, and what would settle it.
19. **Live logs only through the `remote-env` skill,** by its rules: Development and QA without asking, Production USC after one yes that names it, which covers its exports too. In the report, quote a production row by id and time, and summarize the rest. An export is deleted once the issue is resolved.
20. **Read `{path-to-skill}/references/ed-fi.md` first** when the problem involves Ed-Fi, an ODS/API, Ed-Fi Sync or PII obfuscation.

## Execution Steps

### Step 0 — Check the world

This skill is for work repositories only: its code tracing, Helm values, Azure DevOps and Ed-Fi knowledge are the EdWire / EdGraph platform's. Run:

```bash
python -I {path-to-skill}/scripts/check_world.py
```

On exit 0, go to Step 1. On exit 1, stop: say the repository does not look like a work one and why (the script's line), and that the investigation may mislead outside the work world. Go on only when the user says to proceed anyway. When the world was decided by folder or remote owner and `claude.world` is not set, offer `/repo-world edwire`.

### Step 1 — Frame the problem

1. Read `<problem-description>`. When it is empty, ask for it and stop until it is given.
2. Glob every `--logs` and `--dumps` path. Report any that does not exist and stop until the developer corrects it. Report which inputs the run has. With neither logs, dumps nor a live log target (Step 1A), the report rests on the code and the description alone, and every cause is **Inferred**.
3. Ask for `{repositories}`: the absolute paths of the repositories that hold the suspect services. Confirm each is a git repository. Stop when none is.
4. Ask for `{artifact-dir}`. Default to `.incident-investigate/{yyyy-mm-dd}-{slug}/` under the session's working directory, and create it. The skill does not gitignore it; report that.
5. Ask three more questions in one message with item 4. **Environment**: Development, QA, Production USC, or local. **Steps to reproduce**: one line is enough, or numbered steps when the investigator has them. **Did it ever work?** If it did, ask where: a repository, branch or release. Keep the answers as `{environment}`, `{steps}` and `{working-ref}`. The steps say which services and code paths matter, so Step 5 starts from them. Ask nothing else about the incident: the description, logs and dumps carry the rest.
6. For Development, QA or Production USC, ask: "Review the Helm values for {environment}? If so, which repository holds them?" Do not assume the answer: the Helm values also hold the service addresses a repro script needs. On no, skip item 7 and list the review under "Not provable". On yes, keep the answer as `{devops-repo}` (an `owner/repo` or a local path).
7. Check the configuration, then carry on whatever it finds. Name the service from the description and `{steps}`, and confirm its folder under `environments/{env}/_base/` in `{devops-repo}` with Glob or, for a remote repository, with `gh api`. Glob `appsettings*.json` in the suspect repository and pick the one in the service's API project, asking when several fit. Then run two commands, each through its own Haiku subagent with `model: "haiku"` and the brief `Follow {path-to-skill}/BRIEF-SCRIPT-RUNNER.md.` plus the command on one line. The second needs what the first prints and the investigator's answer in between, so they cannot share a subagent:
   - first: `python -I {path-to-skill}/scripts/branch_context.py --env {env} --code-repo {owner/repo} --devops-repo {devops-repo} --service {service}`
   - second: `python -I {path-to-skill}/scripts/config_diff.py --code {repo-or-path} --code-ref {code_branch} --appsettings {path}... --devops {devops-repo} --devops-ref {argo_tracks} --env {env} --service {service}`

   `{env}` is `development`, `qa` or `production`. Put the `{code_branch}` and `{argo_tracks}` the first command printed into the second. Before it, ask the investigator whether the environment really follows `{argo_tracks}`: the script reads what `main` says, and the live Argo app may track another branch. When it does not, pass that branch as `--devops-ref`. When `{repositories}` gives a local path, the scripts read the branch that is checked out and print `local checkout ... NOT read` or a `note:` line; report that the branch was not the one named, or check out `{code_branch}` first when the investigator agrees. Read the rows as leads, never as the cause: a `list` row where Helm holds entries the appsettings lack, or an `unset` row for a key the exception names, is where to look in Step 5. Keep `{deployed-at}`, the date on the `values_commit` line, for Step 5.
8. Take the facts out of the description with a script, not by reading it again. Write `<problem-description>` to `{artifact-dir}/description.txt` and run `python -I {path-to-skill}/scripts/extract_facts.py {artifact-dir}/description.txt`. It prints one fact per line: the exceptions, `file:line` frames, ids, times, requests, status codes, event and handler names, commits and work item numbers the text holds. Step 5 reads the frames and names. A pasted exception proves only what it literally says, so label any cause drawn from it **Inferred** until an export shows it.
9. With logs, run `python -I {path-to-skill}/scripts/scan_logs.py offset {log-file}...`.
   - **Exit 0:** keep the reported offset as `{utc-offset}`. It is 0 when every timestamp carries its own zone.
   - **Exit 1:** no Kafka line carries a timestamp. Ask the developer for the time zone their Kibana or server used, or compute it in Step 4 from one event that a dump also holds.

### Step 1A — Get the logs from the environment

Run this step without `--logs`, when `{environment}` is Development, QA or Production USC. With `--logs`, the files come first, and this step only fills a gap they leave.

1. Load the `remote-env` skill and run its `list`. Look for the environment's target of kind `elasticsearch`. When there is none, its key is not set or it cannot be reached, say so in one line with the fix, go on without logs, and list them under "Not provable".
2. Follow that skill's `ELASTICSEARCH.md` and the Vault note it names. Take the window from the description, with a margin on each side, and the ids, exceptions and service names from `extract_facts.py`. Without a time, ask for one.
3. **Count first,** in every environment: errors by service and type in the window. Then follow the `trace.id` of a row that matches the symptom.
4. **Export when it is too much to read:** when the counts show more rows than fit in the conversation, export the services and window that matter with `--export`, `METADATA _id` and `SORT @timestamp DESC`. Use the path it prints as `{log-file}` in item 9 of Step 1 and in Steps 3 and 4. The timestamps are UTC, so `{utc-offset}` is 0.
5. **Otherwise** skip Steps 3 and 4, and answer their questions with narrow queries: the first failing `trace.id`, its actor, its rows in order, and what is absent.
6. A live row is evidence like any other: cite its stream, id and UTC time.

### Step 2 — Reconstruct the events from the dumps

Skip this step without `--dumps`.

1. Extract each `.zip` with `python -I -m zipfile -e {zip} {artifact-dir}/dumps/{name}`. A `.json` or `.jsonl` file, or a directory of them, is read where it lies.
2. BSON is read natively, so no MongoDB Database Tools are needed. A file the script cannot read, such as a truncated `.bson`, is named on stderr and skipped. List each under "Not provable" in Step 8.
3. Run `python -I {path-to-skill}/scripts/trace_dump.py {dump-dir} --summary`. It prints each collection with its row count and time range, the most common events, and bursts. Names are `{service}-svc-{collection}`, with a `{database}.` prefix on an export from Compass or mongoexport. Take database and collection names from this output, never from a file name: a developer may add a label such as `-development` to a file name. Any script that touches a database uses the names printed here. Report which `*-outbox`, `*-inbox`, `changelog-svc-logs` and state collections exist, and the newest time. That time is the snapshot time. Say what each absent collection costs: with no inbox, nothing proves a consumer received an event; with no changelog, no actor; with no state, no current value. Step 8 lists these under "Not provable".
4. Pick seeds from the description. A person name or a school code is a weak seed: run `python -I {path-to-skill}/scripts/trace_dump.py {dump-dir} {name} --hops 0` and read the ids from the payloads or state documents. Add `--include "{collections}"` to skip bulk collections. Take every id for each record named, plus every external id. Events of one record often carry different aggregate ids: one for the user, one for an organization assignment. Use the `userId`-style field of the payload as a seed, not only the aggregate id.
5. Reconstruct first, before reading single rows:
   `python -I {path-to-skill}/scripts/trace_dump.py {dump-dir} {seed}... --pipeline --hops N --exclude "{noisy-collections}"`
   Each line is one `correlationId`: the services and events a request passed through, in order. Exclude collections that bulk-load and bury the signal, for example `schools|feeder|webhook`. If stderr reports that widening stopped, narrow the seeds. Do not raise the limit. With one service's outbox alone, each chain holds one event; read the rows in item 9 instead.
6. When `--summary` shows a burst, the record under study may be one of many. Run `python -I {path-to-skill}/scripts/trace_dump.py {dump-dir} --cohort {event} --then {reversing-event} --key {fields}`. It counts the records that raised the event and the ones that later raised the reversing event. `{fields}` are the payload fields that identify a record, such as `userId,id`; the first one present wins. Keep the counts for Step 6 and Step 8.
7. Read the chains. Name the actor of each group from `producedBy`, `createdBy`, or a `source` field in the payload, such as `EdFiSync` or `Manual`; an opaque client id is a service account or an integration client, not a person. Mark the first group whose result matches the symptom. Note what is absent: no row in another service's outbox or inbox for the same ids means nothing downstream reacted.
8. Read the state the failure needed. The error names a condition: a status, a role, an assignment. Read that field in the payload of the last event before the failure, not only the event name. A later event that carries the same value shows that nothing changed it in between.
9. For the marked groups, run the seed command without `--pipeline` to read the rows. Add `--full` only for the one or two rows that need the whole payload. When it hides rows, do not raise `--max-rows`: narrow the seeds, add `--group` for one counted line per event, or add `--out {artifact-dir}/rows/timeline.tsv` and have Haiku subagents read the files (ground rule 5).
10. Write the result to `{artifact-dir}/pipeline.md`: one chain or timeline per marked group, with UTC times, the service that raised each event, the burst and cohort counts, and what is absent. Step 5 reads it to choose the handlers to trace.

### Step 3 — Digest and triage the logs

Skip this step without a log file, from `--logs` or from Step 1A.

1. Run `python -I {path-to-skill}/scripts/scan_logs.py digest {log-file}... --out {artifact-dir}/digest --utc-offset {utc-offset}`. It prints the digest files and their line counts. A `#` warning on stderr, such as rows skipped for an unreadable timestamp, goes under "Not provable" in Step 8. Read `overview.txt` here.
2. Dispatch one Haiku subagent per `errors-*.txt` file, all in one message so they run together. Add a `templates-*.txt` file only for a service the description or a lead names. Use the `Agent` tool with `model: "haiku"`. Each brief is two lines: `Follow {path-to-skill}/BRIEF-LOG-TRIAGE.md.` and `File: {digest-file}. Problem: {problem-description}`. The file holds the task, the output format and the ban on conclusions about cause, so this run does not repeat them.
3. Keep the returned bullets as leads. Step 4 checks each one with a script.

### Step 4 — Pin the failure in the logs

Skip this step without a log file, from `--logs` or from Step 1A.

Use `python -I {path-to-skill}/scripts/scan_logs.py find {log-file}... --utc-offset {utc-offset}` with `--grep`, `--level`, `--service`, `--trace`, `--from` and `--to`. Add `--traces` to print every row of each `trace.id` a match belongs to. Start from the window and ids in `{artifact-dir}/pipeline.md` when Step 2 ran.

1. Check each Haiku lead against the rows with a narrow `find`: its `--trace` or `--grep` and a `--from` and `--to` around its time. Drop a lead that the rows do not show. A `find` that still hides rows gets `--group`, then `--out {artifact-dir}/rows/{name}.tsv` and Haiku subagents (ground rule 5).
2. Group rows by `trace.id`: one id is one request. Name the actor from the `user=` field.
3. Mark the first group whose result matches the symptom. Everything after it is a consequence; everything before it is context.
4. Link a log to a dump event when both exist. A Kafka consumer line carries `correlation id: '{hex}'`; the outbox `correlationId` is usually the same value written with dashes. Compare with the dashes removed, and report the link **Inferred** unless the event name and time agree too.
5. Note what is absent: a request with no error row, or a service with no row at all in the window.

### Step 5 — Trace the code

Run this step on every run.

1. List the suspects. Take event names from `{artifact-dir}/pipeline.md`; logger names and message templates from Step 4, found in the code by searching for the template text; the `file:line` frames of any exception pasted in the description; and the endpoint, entity and field names from the description.
2. For each repository in `{repositories}` that holds a suspect, dispatch a Sonnet subagent with the `Agent` tool and `model: "sonnet"`. Dispatch them in one message. Each brief is `Follow {path-to-skill}/BRIEF-CODE-TRACE.md.` and `Repository: {repository}. Suspects: {suspects}. Facts: {observed-facts}`, with the facts as data and no theory. The file holds the task and the output: the entry point, the `file:line` path, every branch that matches the facts, every check along the path whether it passed or failed, and for a gRPC entry point the `.proto` file, service, method and request message.
3. Read every cited `file:line` yourself. Discard a citation the code does not bear out. Compare the checks: the cause is often a gap between a check that passed and one that failed, such as an assignment check that ignores the status the next call requires.
4. Run `git log -n 10 --format="%h %ad %an %s" --date=short -- {files}` on the files in the path. Compare the commits with the branch or build the developer says was running. A fix merged after the event cannot explain it. Report the commits.
5. Read the cache line of each trace: the brief makes the subagent name any cache on the path with `file:line`, or say none. When it names none, drop caching from the hypotheses. When it names one, the cause may be stale data; test that against the timeline.
6. Check the packages of the services the trace names, when the investigator allows it and the environment is Development, QA or Production USC. This run knows the services only now, which is why the check sits here. Dispatch one Haiku subagent with `model: "haiku"` and the brief `Follow {path-to-skill}/BRIEF-SCRIPT-RUNNER.md.` plus one command per service: `python -I {path-to-skill}/scripts/package_check.py --code {repo-or-path} --code-ref {code_branch} --path {service-source-dir} --org {github-org} --env {env} --deployed-at {deployed-at}`. Omit `--deployed-at` for Development. A `bump` row is a suggestion to raise a version. An `after-build` row is a release newer than the build that reached QA or Production: a hotfix or later release the release branch may have missed. A `before-build` row existed at build time and was not taken. These are leads for the report, not causes; a version gap explains a failure only when the trace shows the failing code comes from that package. On `unavailable:`, follow ground rule 15.
7. Trace how a name is built. When an error says a key, secret, collection, tenant or id was not found and the investigator says it exists, the brief makes the subagent report how the lookup name is built: prefix, suffix, default parameters. Compare the effective name with the appsettings and Helm values from Step 1. A default argument such as `addPrefix = true` is a common gap.
8. When `{working-ref}` is set, dispatch a second Sonnet subagent for that repository or branch with the same suspects, and compare the two paths. The difference is the first lead.

### Step 6 — Check with a control and test the hypotheses

1. Find a second record that went through the same event, request or code path. After a burst, the cohort from Step 2 is the control: the records that raised the same event, and which of them later differed. Otherwise use the dump event counts or a second `find`, and prefer a record from a different time or a different actor.
2. Compare it with the studied record. The same symptom supports a systematic cause. A different outcome means the cause depends on the input: name the input. When the studied record is one of many, state how many, and whether any came back.
3. Give every hypothesis the description raises a verdict, including each commit, pull request or fix it names. Test it against the timeline: did the event happen before the change, did the ids exist in the other tenant, did the same actor act. A hypothesis no row or document involves is reported as unrelated, with that reason.
4. When a consumer's document is in the dump, compare its write time with the producing event. A write seconds after the last event shows the consumer processed it, which rules out a lost or failed sync.
5. With no logs and no dumps, there is nothing to compare against. Report that, and do not invent a control.

### Step 6A — Try other ways to confirm

Run this step while the cause is **Inferred** or any hypothesis is open. For each one, pick the cheapest experiment that could prove or rule it out, run it, and update the verdict. At most three rounds.

1. **Change one thing.** Send a request that differs from the failing one in a single value: the raw id and the transformed id, the other tenant, the other record. An error names only the first thing that failed, so a test with two changes proves nothing.
2. **Replay a pure function locally.** When the cause is a deterministic step (hash, mapping, formatting, URL building), write a script that applies the code's own logic to a synthetic input and compare its output with a dump row or the destination.
3. **Compare with a known good.** Another environment, tenant or record, or `{working-ref}` from Step 1.
4. **Read the live system.** The logs again, through Step 1A, for a new id, service or window. Or a GET, a SELECT or a count, after the investigator approves the target and the credentials. Never write.
5. **Trace the next link.** Who wrote the wrong value, who calls this code, what the configuration sets.
6. **Ask for the one missing input.** A record, a coordinate, a log window or a request body. Say exactly what and why.

After each round say what was tried and what it showed. Stop when the cause is **Confirmed** or a round adds nothing. Step 8 lists every experiment under "Hypotheses".

### Step 7 — Write the repro scripts

For each gRPC entry point from Step 5, write one script. Skip an entry point that is not gRPC, such as an event consumer, and report why no script exists for it.

1. Put the `.proto` files in `{artifact-dir}/repro/protos/`. A file already there is used as it is. Otherwise run `python -I {path-to-skill}/scripts/fetch_protos.py --out {artifact-dir}/repro/protos {source}...`. `{source}` is the `.proto` path Step 5 reported when its repository is in `{repositories}`, or a GitHub blob URL the developer gives. It follows every import and copies nothing else, and a URL is read through `gh` with no clone. On exit 1, report each unresolved import, ask for the URL of the repository that holds it, and run again with the same `--out`. Pass `--root` when the import paths do not start where it guessed.
2. Write the request body as JSON to `{artifact-dir}/repro/{name}.request.json`. Take values from a dump event payload or a log row when one shows them. Mark every other value **Inferred**.
3. Render [`repro-grpc.py`](./templates/repro-grpc.py) with `python -I {path-to-skill}/scripts/render_repro.py --out {artifact-dir}/repro/{name}.py --title {title} --expected {expected} --proto-dir {artifact-dir}/repro/protos --proto {proto-file} --service {service} --method {method} --request-json {request-json}`. `{proto-file}` is the path importers use, relative to `protos/`. `{expected}` describes the output that shows the problem is present.
4. Never edit the rendered script by hand. A change belongs in `{path-to-skill}/templates/repro-grpc.py`, which every script shares.
5. Report the run command from the script's own docstring, and where the protos came from. Do not run it.
6. An HTTP entry point, such as an ODS/API or a REST controller, takes [`repro-http.py`](./templates/repro-http.py), copied to `{artifact-dir}/repro/{name}.py` with its CONFIG block and STEPS filled in by hand. When the developer gives a working script of their own, use it as the base and keep its look and feel. Credentials go where the investigator says, in the CONFIG block or in environment variables (rule 17). Never run it.

### Step 8 — Report

Write the report to `{artifact-dir}/report.md` and show it. Use this order:

1. **Timeline** — only the rows that matter, as a table of UTC time, event and what it shows, with a row for each gap in which nothing happened to the record. Report the log time-zone offset.
2. **Cause** — start with one classification: **bug** (the code deviates from what it should do), **data or configuration issue** (the code is right and a record, a value or a setting is wrong or missing), or **expected behavior** (the system did what its design says). Name the single most likely one with its evidence, and say what would change it. Then **Confirmed** first: what the dump or logs prove, as bullets. Then why the symptom appears, as the code path with `file:line` for the branch that produced it, naming the check that passed and the one that failed. Then why the upstream actor did it, and why nothing will correct it by itself. Label each part **Confirmed** or **Inferred**.
3. **Wider impact** — after a burst or cohort, how many records the same event touched and how many came back. Omit it when the record stands alone.
4. **Control** — the second record and what it showed, or that none existed.
5. **Hypotheses** — each one raised, with the row or document that supports, rules out, or is unrelated to it. Add the environment checks that ran: the configuration rows from Step 1, the package rows from Step 5, and caching. Say for each that it ran and what it showed, or that it did not run and why.
6. **Repro scripts** — the path, the entry point, and which request values are **Inferred**. Say why when an entry point has none.
7. **Not provable** — one line per claim: the claim, and the export that would settle it. For the actor that the outbox lacks, name the request logs or the changelog's `producedBy`. For a log, give the exact message template the code writes on that branch, the id and the actor to search for, and the UTC window. Query it live first (Step 1A); when that is not possible, ask for a Kibana CSV export of that service's logs for the day. Do not ask for a `correlationId` filter: log lines carry `trace.id` instead. Each line also says what Step 6A tried to settle it and why that fell short.
8. **Next step** — the fix, written out. For a data or configuration issue: a paste-ready script under `{artifact-dir}/fix/` with a dry run, and a preflight that prints the database, collection and counts it found and aborts on a mismatch. For a bug: the change as a diff (file, line, before, after) and the branch to cut it from, `{code_branch}` from Step 1. Apply nothing without the investigator's yes (ground rule 14). When the options need the developer's decision, list each in one line: fixing the one record, repairing the whole cohort, and hardening the code that let it through.

### Step 8A — Verify the fix

When the fix was not applied, only the clean-up at the end of this step applies. After the investigator applies it and pastes the output, re-run the repro or the check that failed and compare the two outputs. Append the result to the report as **Confirmed fixed** or still failing. When it still fails, go back to Step 6A.

Once the developer confirms the issue is resolved, delete the log exports this run made with the remote-env runner's `exports delete`, and say which. Leave the developer's own logs and dumps to them.

### Step 9 — Offer the work items

1. Ask whether to file Azure DevOps work items. The default is no. On no, report `{artifact-dir}` and stop.
2. Choose the kind with the developer. A defect takes `bug`: a Bug from [`bug.html`](./templates/bug.html). A needed change with no defect takes `user-story`: a User Story from [`user-story.html`](./templates/user-story.html). Both take a child Task from [`task.html`](./templates/task.html). Ask for the optional tags, area path, iteration path and task estimate. Leave unset any the developer does not give.
3. Draft the title and body of each item from the report. A title is one clause that names the area and the symptom, in the form `{Area}: {what happens}`. Replace every `<!-- guidance -->` comment with content and drop every section the guidance says to omit. Leave the task's `{parentType}` and `{parentId}` for the script to fill.
4. Write `{artifact-dir}/work-items.json` in the spec the script documents, with the repro scripts as `attachments`.
5. Show the drafts and ask for approval. Apply the corrections given.
6. Run `python -I {path-to-skill}/scripts/create_work_items.py {artifact-dir}/work-items.json` and relay the dry run.
7. Ask for approval to create. On approval, run the same command with `--apply` and relay each id and link.
   - **No Azure sign-in:** the script prints the fix, `az login` on the EdWire tenant. Do not run it. The developer signs in, then you re-run.
   - **Partial failure:** the script does not roll back. Report every id it printed. To undo, the developer deletes those work items in Azure Boards.
