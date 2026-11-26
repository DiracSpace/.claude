---
name: finance-write-plan
description: Writes PLAN.md in the finance store: a one-page brief with the 3-month probability range from the projection and the moves to make — amount per ticker, purchase tranches, exit levels and review dates — for the profile's objective.
---

This skill turns the projection and the research into a plan the user can act on by hand. It adds no analysis of its own: every figure comes from `projection.json`, a research report or `objectives.md`.

End state: `{store}/PLAN.md` holds a plan of about one page, and each move in it traces to a file in the store.

`{store}` and the files in it are defined in [`store.md`](../../guidelines/store.md). Tranches, exit levels and review cadence are in [`objectives.md`](../../guidelines/objectives.md). The closing text and wording rules are in [`disclaimer.md`](../../guidelines/disclaimer.md).

## Ground rules

1. **Never place an order or touch an account.** The plan describes moves; the user makes them.
2. **Never include a candidate whose verdict is `avoid`.** A `watch` candidate appears only when the projection included it, and the plan says so.
3. **Use only figures from the store.** A figure the store lacks is written as **not found**.
4. **Follow the language rules in `disclaimer.md`.** The outlook is a model, and the worst case sits beside the best.
5. **Keep it to one page.** About 40 lines. A longer plan has stopped being brief.
6. **Never replace a plan unannounced.** Show what the existing `PLAN.md` loses before writing.

## Execution Steps

### Step 1 — Load the context

Read `{store}/profile.md`, `{store}/projection.json`, `{store}/projection-input.json`, every `{store}/research/*.md` and the latest `{store}/journal/*.md` entry.

Stop when `projection.json` is missing, and name [`finance-project-growth`](../finance-project-growth/SKILL.md) as the skill that writes it. Stop when a ticker in the projection has no report.

### Step 2 — Derive the moves

For each position in the projection:

- **Amount:** the position's amount from the projection, in the profile's currency.
- **Units:** the amount divided by the report's price, rounded down. Name the price's as-of date, and tell the user to check the live price before buying.
- **Currency:** when the report's price currency differs from the profile's, convert the amount first with an exchange rate: the `FIX` rate in `{store}/rates.json` for dollars and pesos, otherwise one the user gives or a sourced one. When the plan shows a rate from `rates.json`, name Banco de México as its source and the rate's date from the file. Name the rate and its date, and write that the model excludes exchange-rate movement. With no rate, write the units as **not found**.
- **Tranches:** one purchase or two to three, as `objectives.md` says for the objective.
- **Exit level:** the stop or review rule `objectives.md` gives for the objective, as a price from the report's price.
- **Review date:** the cadence in `objectives.md`, counted from today.

Compare with the holdings of record (the journal's Positions table, otherwise the profile). A held position the plan does not include becomes a move to review, never an instruction to sell.

### Step 3 — Write the plan

Fill [`PLAN.md`](./PLAN.md):

- **`{objective}`, `{capital}`, `{currency}`, `{horizonMonths}`**: from the profile.
- **`{days}`, `{correlation}`**: from the projection's assumptions.
- **`{writtenAt}`**: the UTC time of the run.
- Replace each guidance comment with content and drop an empty section.

Show the plan to the user, and ask whether to write it. Write `{store}/PLAN.md` after the user agrees.

### Step 4 — Hand off

Report the path written. Offer [`finance-checkpoint`](../finance-checkpoint/SKILL.md) to record the starting state in the journal. Never start it unprompted.
