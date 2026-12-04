---
name: finance-fetch-rates
description: Fetches the latest USD/MXN FIX exchange rate and the 28-day CETES and TIIE rates from Banxico's SIE API with a script, caching values and staying within Banxico's query limits, and saves them with their source in rates.json in the finance store. Needs a token the user makes once by hand.
argument-hint: "[series] [--refresh]"
allowed-tools: Read Grep Glob Bash(uv run --script *banxico_series.py:*)
---

This skill gets official Mexican rates for the plan. The USD/MXN FIX rate converts a price in dollars to pesos. The CETES and TIIE rates give a risk-free baseline. [`banxico_series.py`](./banxico_series.py) owns the request, the limits and the output; this file decides what to ask for and what to report.

End state: `{store}/rates.json` holds the latest value and date of each requested series, with Banxico named as the source, and no token has appeared in the chat.

`{store}` and the files in it are defined in [`store.md`](../../guidelines/store.md). The links, the query limits and the series ids are in [`API-REFERENCE.md`](./API-REFERENCE.md).

## Parameters

- **`[series]`** — the series to fetch, separated by commas. Each is an alias (`FIX`, `CETES28`, `TIIE28`) or a SIE series id. Defaults to the three aliases. Refuse any other form.
- **`[--refresh]`** — ask Banxico again even when a cached value is fresh. Use it only when the user asks for a fresh value.

## Ground rules

1. **Never ask for, print or store the token in the chat.** The user keeps it in a file or an environment variable, as [`GET-A-TOKEN.md`](./GET-A-TOKEN.md) says.
2. **Serve from the cache first.** A value that is still fresh is not queried again: the rates change once per business day or per week, and every query counts against the limits. Never add `--refresh` unasked.
3. **Never get around the query limits.** Never delete the usage ledger, call the API another way, or retry after a refusal. The script's exit 4 is final until the time it names.
4. **Never place an order or touch an account.** The skill reads public data and writes files in `{store}`.
5. **Name the source with every rate.** Report Banco de México and the `source_url` the script prints, as Banxico's terms ask.
6. **Report the date of each value.** A rate is the latest Banxico had, not a live quote.

## Execution Steps

### Step 1 — Load the context

Read `{store}/profile.md` and the latest `{store}/journal/*.md` entry, when they exist. They name the currencies the plan uses.

### Step 2 — Fetch

Run from the session's working directory, with one `--series` for each requested series:

```bash
uv run --script "{path-to-skill}/banxico_series.py" --series "{series}" --output "{store}/rates.json"
```

Add `--refresh` only when the user passed `[--refresh]`.

The script prints JSON with `series`, `errors` and `warnings`. Take its values as given.

- **Exit 0:** continue to Step 3.
- **Exit 1:** some series failed. Report each error, and continue to Step 3 with the series that succeeded and any stale value.
- **Exit 2, no token:** give the user [`GET-A-TOKEN.md`](./GET-A-TOKEN.md) and stop. The skill cannot make the token.
- **Exit 2, any other message:** relay it and stop. An argument is wrong.
- **Exit 3:** relay each error. A rejected token needs a new one from `GET-A-TOKEN.md`. Report any stale cached value the script still served, marked stale, and stop.
- **Exit 4:** nothing was sent, because a limit would be passed or the service has the token blocked. Relay the time the message gives. Continue to Step 3 only with the cached values the script still served, marked stale.

### Step 3 — Report

Report one table: series, value, date, and whether the value is new, cached, or stale, with the time Banxico was last asked (`queried_at`). Say what each date means, as `API-REFERENCE.md` explains under "What the date means": a `TIIE28` date after today is the next business day's rate, and a `CETES28` date is the weekly auction. Give the source line with Banco de México and the `source_url`. A `stale` value is the last one the script had, and the error says why it was not refreshed: say so, and never present it as current. Report every entry in `warnings`: a title that does not match its alias means the series id is suspect, so name it and do not rely on that value.

State where the file was written. Say that `rates.json` replaces the earlier snapshot.

### Step 4 — Hand off

Offer [`finance-write-plan`](../finance-write-plan/SKILL.md), which uses the `FIX` rate to convert a price in dollars. Never start it unprompted.
