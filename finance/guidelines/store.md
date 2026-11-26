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
├─ journal/{timestamp}.md    one immutable entry per checkpoint
├─ .credentials/             tokens the user makes by hand, such as banxico.token
└─ .cache/                   bookkeeping a script keeps, such as banxico-usage.json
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

A token in `.credentials/` is made by the user, and no skill writes, prints or asks for it.

A skill writes only its own file. A skill that finds a file it needs missing names the skill that writes it and stops.

## Journal

- **Name:** `journal/{YYYY-MM-DD}T{HH-MM-SS}Z.md`, the UTC time of the write, with `-` where a clock has `:`. Read the clock in UTC (`date -u +%Y-%m-%dT%H-%M-%SZ`, or `(Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH-mm-ssZ")`). The names sort in time order.
- **Created once, never edited or deleted.** Before writing, list `journal/` and confirm the name is free; when it is taken, use the next free second. A correction is a new entry that says what it corrects.
- **The latest entry stands alone.** It carries forward every open question from the one before it. A question is dropped only when this session resolved it, and the entry says how under Decisions.
- **Holdings of record.** The Positions table in the latest entry is the user's holdings. Before the first entry, the holdings in `profile.md` are.
- **Statements stay outside.** [`finance-import-holdings`](../skills/finance-import-holdings/SKILL.md) reads a broker statement and passes positions to the checkpoint. The store holds the positions and never the file, nor any account number, name or address from it.

## Every skill starts the same way

Read `profile.md` and the latest journal entry, when they exist. They are the context of the run, and a skill never asks the user again for a figure they hold.
