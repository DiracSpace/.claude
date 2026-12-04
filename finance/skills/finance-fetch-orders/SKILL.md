---
name: finance-fetch-orders
description: Reads the filled GBM+ orders of a date range with a script and saves the buys and sells, with commission and VAT, to orders.json in the finance store, one request per day with a cache and a hard request cap. Read-only; needs a session from finance-connect-broker.
argument-hint: "[--since YYYY-MM-DD] [--until YYYY-MM-DD]"
disable-model-invocation: true
allowed-tools: Read Grep Glob Bash(uv run --script *gbm_orders.py:*)
---

This skill gets what the broker recorded for each trade: the fill price, the units, the commission and the VAT. A statement shows only the monthly totals. [`gbm_orders.py`](./gbm_orders.py) owns the requests, the cache and the limits; this file decides the range and reports the result.

End state: `{store}/orders.json` holds every filled order of the range with its source and the time it was read, and the user knows which days were read, which came from the cache and which were left for the next run.

`{store}` is defined in [`store.md`](../../guidelines/store.md). Run [`finance-connect-broker`](../finance-connect-broker/SKILL.md) first when the session is missing.

## Parameters

- **`[--since YYYY-MM-DD]`** — the first day. Defaults to the day after the last day read in `orders.json`, else the date of the oldest journal entry. Refuse a date in the future.
- **`[--until YYYY-MM-DD]`** — the last day. Defaults to today.

The skill reads the `trading` account only. The Trading USA account lists no orders, as [`gbm-api.md`](../../guidelines/gbm-api.md) records, so it is not a parameter.

## Ground rules

1. **Read only.** Never place, change or cancel an order. The script has no such request.
2. **Never get around the request cap.** The endpoint takes one day per request. The script stops at its cap and leaves the rest for the next run. Never raise the cap, and never run it twice in a row to pass it.
3. **Serve from the cache first.** A past day does not change once read. Only today is read again.
4. **Never keep an identifier.** `orders.json` holds no contract, account or user id. Report none in the chat.
5. **Report what is missing.** A day the script did not read is not a day without trades.

## Execution Steps

### Step 1 — Load the context

Read `{store}/profile.md`, the latest `{store}/journal/*.md` entry and `{store}/orders.json`, when they exist.

### Step 2 — Fetch

```bash
uv run --script "{path-to-skill}/gbm_orders.py" --output "{store}/orders.json"
```

Add `--since` and `--until` only when the user passed them, and `--since` with the oldest journal date when `orders.json` does not exist yet. The script works out the rest of the range from the file.

The script prints JSON with `read_days`, `cached_days`, `pending_days`, `orders`, `implied_commission_rate` and `errors`. Take its values as given.

- **Exit 0:** continue to Step 3.
- **Exit 2, no session:** invoke [`finance-connect-broker`](../finance-connect-broker/SKILL.md) and stop.
- **Exit 2, a wrong argument:** relay the message and stop.
- **Exit 3, session refused:** invoke `finance-connect-broker`, then stop.
- **Exit 4, request cap reached:** continue to Step 3 with `pending_days`, and say that a later run reads them.
- **Exit 5, the service failed:** relay each error and continue to Step 3 with the days already read.

### Step 3 — Report

Report one table: date, ticker, buy or sell, units, price, commission and VAT. Add the days read, cached and pending. Give the `implied_commission_rate`, and say which of the open journal questions the orders answer, such as a missing commission.

### Step 4 — Hand off

Offer [`finance-sync-holdings`](../finance-sync-holdings/SKILL.md), which checks the journal's positions against the account. Never start it unprompted.
