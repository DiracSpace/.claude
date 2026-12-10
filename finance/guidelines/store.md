# Store

Where the finance skills keep the user's data. The store is `~/.finance/`, outside every repository, so personal figures are never committed. Resolve `~` with `$HOME`, or `%USERPROFILE%` on Windows. Create a missing directory when a skill first writes to it.

```
~/.finance/
├─ profile.md                goal, capital, horizon, objective, risk, holdings
├─ candidates.md             the tickers under consideration
├─ research/{TICKER}.md      one report per candidate
├─ projection-input.json     what the projection ran on
├─ projection.json           the projection's result
├─ PLAN.md                   the brief plan
├─ rates.json                latest official rates, with their source
├─ orders.json               the filled broker orders of a date range, with commission and VAT
├─ events.json               public context on world events: news coverage and aircraft counts
├─ sources.json              each ticker's official website and the documents registered from it
├─ sources/{TICKER}/{id}.txt the text of one registered document
├─ NEXT.md                   where the guidance has the user: the step, the road, what was done
├─ journal/{timestamp}.md    one immutable entry per checkpoint
├─ .credentials/             tokens: banxico.token the user makes by hand; gbm-session.json or gbm-session.bin a login script writes
└─ .cache/                   what a script keeps between runs: banxico-usage.json (request ledger), banxico-series.json (latest values), gbm-usage.json (request ledger), gbm-orders.json (past days of orders), live-positions.json (the last read of the account), gdelt-news.json, adsb-military.json and aircraft-history.json (world events)
```

There is one portfolio. A second portfolio is a second store, and no skill creates one.

## Who writes what

| File                    | Written by                                                                              |
| ----------------------- | --------------------------------------------------------------------------------------- |
| `profile.md`            | [`finance-define-goal`](../skills/finance-define-goal/SKILL.md)                         |
| `candidates.md`         | [`finance-pick-candidates`](../skills/finance-pick-candidates/SKILL.md)                 |
| `research/{TICKER}.md`  | [`finance-research-candidate`](../skills/finance-research-candidate/SKILL.md)           |
| `projection*.json`      | [`finance-project-growth`](../skills/finance-project-growth/SKILL.md)                   |
| `PLAN.md`               | [`finance-write-plan`](../skills/finance-write-plan/SKILL.md)                           |
| `journal/`              | [`finance-checkpoint`](../skills/finance-checkpoint/SKILL.md)                           |
| `rates.json`            | [`finance-fetch-rates`](../skills/finance-fetch-rates/SKILL.md)                         |
| `orders.json`           | [`finance-fetch-orders`](../skills/finance-fetch-orders/SKILL.md)                       |
| `events.json`           | [`finance-scan-events`](../skills/finance-scan-events/SKILL.md)                         |
| `sources.json`, `sources/` | [`finance-register-source`](../skills/finance-register-source/SKILL.md)              |
| `NEXT.md`               | [`finance-next-step`](../skills/finance-next-step/SKILL.md)                             |

A token in `.credentials/` is made by the user, and no skill writes, prints or asks for it. The one exception is the GBM+ session: `gbm_login.py`, which only the user runs, and `gbm_session.py refresh` write it, and nothing prints it. `finance-sync-holdings` writes `.cache/live-positions.json`, and nothing else, unless the user confirms `--apply`.

A skill writes only its own file. A skill that finds a file it needs missing names the skill that writes it and stops.

## Journal

- **Name:** `journal/{YYYY-MM-DD}T{HH-MM-SS}Z.md`, the UTC time of the write, with `-` where a clock has `:`. Read the clock in UTC (`date -u +%Y-%m-%dT%H-%M-%SZ`, or `(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH-mm-ssZ")`). The names sort in time order.
- **Created once, never edited or deleted.** Before writing, list `journal/` and confirm the name is free; when it is taken, use the next free second. A correction is a new entry that says what it corrects.
- **The latest entry stands alone.** It carries forward every open question from the one before it. A question is dropped only when this session resolved it, and the entry says how under Decisions.
- **Holdings of record.** The Positions table in the latest entry is the user's holdings. Before the first entry, the holdings in `profile.md` are.
- **Statements stay outside.** [`finance-import-holdings`](../skills/finance-import-holdings/SKILL.md) reads a broker statement and passes positions to the checkpoint. The store holds the positions and never the file, nor any account number, name or address from it.

## Guidance state

`NEXT.md` is a cache of the user's path, not a record. It is replaced at each visit and copies forward what the user did and the tips given. The journal holds the figures, and the plan holds the moves. When `NEXT.md` disagrees with either, they win. [`guidance.md`](./guidance.md) defines the states.

## Registered sources

`sources.json` maps a ticker to the issuer's official website and to the documents the user downloaded from it. Each document has a kind, an as-of date (the date the document shows, never the download date), its page count and the path of its extracted text under `sources/{TICKER}/`. The store keeps text and a file name, never the file, and never a broker statement.

A registered document is **old** when its as-of date is more than 120 days back for a `results` document, and more than 400 days back for any other kind. A skill that cites an old document says so, and checks the registered site for a newer one before relying on a figure. A document with no as-of date is of unknown age, and is reported as that.

## Stale positions

A set of positions is **stale** when it is more than 2 days old. A broker statement is stale on the day it can be downloaded, because a statement is issued after its closing date, and so is a journal entry nobody has updated.

A skill that takes positions from a stale source never presents them as current. It says how old they are, and asks what changed since: each trade (ticker, buy or sell, quantity, price, date), each deposit or withdrawal, and the cash now. It applies the changes on top, and marks each figure as coming from the source or from the user. When the user reports no change, the skill records that, with the source's date.

## Every skill starts the same way

Read `profile.md` and the latest journal entry, when they exist. They are the context of the run, and a skill never asks the user again for a figure they hold.
