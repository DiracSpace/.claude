# Tests for incident-investigate

Standard library only: no install step. From this skill's directory:

```
python -I -B -m unittest discover -s tests
```

About 110 tests, about 14 seconds. `-B` keeps bytecode out of the skill directory.

| File | Covers |
| --- | --- |
| `test_trace_dump.py` | A planted, known incident in five dump formats (JSON, JSONL, CSV, text, BSON) and two outbox shapes: the burst, the cohort counts, one user's timeline, a negative control, and malformed BSON that must never hang |
| `test_fastio.py` | The BSON reader, the range splitter and the process pool |
| `test_scan_logs.py` | Kibana CSV, Elasticsearch JSON, one-object-per-line JSON, Serilog compact JSON and text logs; time zones; rows it cannot read |
| `test_output_budget.py` | The token budget: `extract_facts.py`, the 40-row caps, `--out FILE`, the size note on stderr, and that both Haiku briefs hold their rules |
| `test_environment_checks.py` | `config_diff.py`, `package_check.py`, `branch_context.py` and `ghcli.py`: a Helm topic list that outgrew its appsettings, comments and trailing commas in appsettings, secrets never printed, the newest-release and date rules, and a missing or refused `gh` exiting 2 with the fix. The feed is stubbed; no test touches the network |
| `test_check_world.py` | The work-world guard: `claude.world` wins, then the folder, then the `origin` owner; a personal remote or no signal is refused |
| `test_tools.py` | `fetch_protos.py`, `render_repro.py` and `create_work_items.py`, with no network |

`fixtures.py` builds the synthetic outbox. It holds no real data. The planted error is 50 users deactivated inside one
second, none reactivated, and one of them re-assigned by hand later; the expected counts are in its docstring.
