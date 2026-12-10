---
name: finance-sync-holdings
description: Compares the positions and cash GBM+ shows now with the journal's holdings and reports every difference as a dry run. With --apply and the user's confirmation, records the live positions through finance-import-holdings. Cross-checks quantity and cost against orders.json when it exists.
argument-hint: "[--apply] [--account trading | usa]"
disable-model-invocation: true
allowed-tools: Read Grep Glob Bash(uv run --script *gbm_positions.py:*) Bash(uv run --script *diff_holdings.py:*)
---

This skill answers one question: does the journal match the account? [`gbm_positions.py`](./scripts/gbm_positions.py) reads the live positions; [`diff_holdings.py`](./scripts/diff_holdings.py) compares them with the journal. Without `--apply` the skill writes nothing outside a cache.

End state: the user has the list of differences between the journal and the account, and, only after `--apply` and a confirmation, a journal entry that holds the live positions.

`{store}`, the journal and the "holdings of record" rule are in [`store.md`](../../guidelines/store.md).

## Parameters

- **`[--apply]`** — after the dry run, record the live positions. Without it the run is a dry run and writes only `{store}/.cache/live-positions.json`.
- **`[--account trading | usa]`** — the account to read. Defaults to `trading`. The `usa` account lists positions only, and its prices are in pesos, as [`gbm-api.md`](../../guidelines/gbm-api.md) records.

## Ground rules

1. **Dry run first, always.** `--apply` runs the same dry run and then asks. Never write the journal in a run without the flag.
2. **The journal and the plan win until the user confirms.** The live positions replace the holdings of record only after the confirmation in Step 4.
3. **Never place an order or change the account.**
4. **Never keep an identifier.** Report no contract, account or user id.
5. **Report the age of every figure.** A live position is as old as its `fetched_at`; the market price in it is the last one the broker had.
6. **A figure the account lacks is not found.** Never estimate a cost per unit.

## Execution Steps

### Step 1 — Load the context

Read `{store}/profile.md`, the latest `{store}/journal/*.md` entry and `{store}/orders.json`, when they exist. `{journalEntry}` is the path of that latest entry. Stop when no entry exists, and name [`finance-checkpoint`](../finance-checkpoint/SKILL.md), which writes it.

### Step 2 — Read the account

```bash
uv run --script "{path-to-skill}/scripts/gbm_positions.py" --account "{account}" --output "{store}/.cache/live-positions.json"
```

- **Exit 0:** continue to Step 3.
- **Exit 2, no session, or exit 3, refused:** invoke [`finance-connect-broker`](../finance-connect-broker/SKILL.md) and stop.
- **Exit 4, the service failed:** relay the message and stop.

### Step 3 — Compare

```bash
uv run --script "{path-to-skill}/scripts/diff_holdings.py" --live "{store}/.cache/live-positions.json" --journal "{journalEntry}" --orders "{store}/orders.json"
```

Omit `--orders` when the file does not exist. The script prints each position as `same`, `new`, `gone` or `changed`, with the live and journal figures and, when orders are given, whether the orders replay to the live quantity and cost.

- **Exit 0:** continue with the report below.
- **Exit 2, the journal has no Positions table, or an argument is wrong:** relay the message and stop.

Report the differences as a table, and say that the run changed nothing. Name each difference the orders do not explain: it is a trade outside the range read, a deposit, or a journal error. Without `--apply`, stop here and offer `--apply`.

### Step 4 — Confirm and record

Ask the user to confirm the live positions as the new holdings. On a refusal, report that nothing was written and stop. On a confirmation, invoke [`finance-import-holdings`](../finance-import-holdings/SKILL.md) with `{store}/.cache/live-positions.json` as its `<file>`, and report that it records the positions as a journal entry through `finance-checkpoint`.
