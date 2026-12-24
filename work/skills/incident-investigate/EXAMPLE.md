# Examples — incident-investigate

`/work:incident-investigate <problem-description> [--logs <file>...] [--dumps <dump-dir | file | zip>...] [--hops N]`

The description is positional and required. Logs, dumps and `--hops` are optional: without `--logs`, the run reads the environment's logs live when a log target is set up. Logs may be CSV, JSON or text; dumps may be BSON, JSON, CSV or text. With none of them, the run traces the code from the description alone.

| Invocation                                                                                                              | Effect                                                         |
| ----------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| `/work:incident-investigate "Year reset never finishes in prod" --logs ~/Downloads/ods-reset.csv`                    | traces the code, checked against the Kibana export             |
| `/work:incident-investigate "Consolidate leaves a blank contact" --logs ~/Downloads/enrollment-qa.csv --dumps ~/Downloads/enrollment-dump-qa.zip` | rebuilds the event pipeline from the dump, then the logs and code |
| `/work:incident-investigate "Student 10000001 has no contacts" --dumps ~/dumps/qa`                                   | rebuilds the event pipeline from an extracted dump directory   |
| `/work:incident-investigate "Forms returns 500 for Ada Reese: user not active at UsersRepository.cs:57" --dumps ~/Downloads/edgraph.identity-svc-outbox.json` | reads one outbox export, finds the mass deactivation behind it |
| `/work:incident-investigate "Invite emails stop after 10:15" --logs ~/logs/app.log ~/logs/es.json` | reads a text log and a JSON export together, in UTC |
| `/work:incident-investigate "Enrollment search is slow" --logs a.csv b.csv`                                          | digests several exports together, dropping overlapping rows    |
| `/work:incident-investigate "Student 10000001 has no contacts" --dumps ~/dumps/qa --hops 2`                         | widens the dump search twice                                   |
| `/work:incident-investigate "Why does the invite fail?"`                                                             | traces the code only; every cause is Inferred                  |
| `/work:incident-investigate "Invites fail in QA since 10:15 UTC"` | reads QA's logs live, exports the matching rows, and deletes the export once resolved |

**Refuses:** to run without a description, to restore a dump into a database, and to run a repro script itself.
